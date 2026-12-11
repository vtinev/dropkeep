"""Listings: the listing list, map, facets, live collection and detail."""

from __future__ import annotations

import asyncio
import json
import operator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query
from loguru import logger
from sse_starlette.sse import EventSourceResponse

from dropkeep.analytics.queries import listing_history, score_listing_deal
from dropkeep.api.deps import Auth, Paging, Session, csv_list, title_words
from dropkeep.core.enums import ListingKind, ListingStatus, SourceKind
from dropkeep.core.models import Listing, PricePoint, Source
from dropkeep.core.schemas import Filters, ListingOut

router = APIRouter(tags=["catalog"], dependencies=[Auth])


@dataclass
class ListingFilters:
    """Query filters shared by the listing list and the listing map."""

    kind: str | None = None
    q: str | None = None
    city: str | None = None
    region: str | None = None
    district: str | None = None
    districts: str | None = None
    property_type: str | None = None
    property_types: Annotated[str | None, Query(description="Comma-separated property types")] = (
        None
    )
    min_price: float | None = None
    max_price: float | None = None
    min_area: float | None = None
    max_area: float | None = None
    min_rooms: int | None = None
    max_rooms: int | None = None
    max_price_per_m2: float | None = None
    min_floor: int | None = None
    max_floor: int | None = None
    not_ground_floor: bool = False
    not_top_floor: bool = False
    min_year: int | None = None
    max_year: int | None = None
    posted_within_days: Annotated[int | None, Query(ge=1, le=365)] = None
    reduced_within_days: Annotated[int | None, Query(ge=1, le=365)] = None
    has_water: bool = False
    has_electricity: bool = False
    source_id: int | None = None
    source_ids: Annotated[str | None, Query(description="Comma-separated source ids")] = None
    include_duplicates: bool = False

    def apply(self, stmt):
        stmt = stmt.where(Listing.status == ListingStatus.ACTIVE.value)
        if not self.include_duplicates:
            stmt = stmt.where(Listing.duplicate_of_id.is_(None))
        if self.kind:
            stmt = stmt.where(Listing.kind == self.kind)
        if (match := title_words(Listing.normalized_title, self.q)) is not None:
            stmt = stmt.where(match)
        stmt = self._apply_location(stmt)
        stmt = self._apply_property_types(stmt)
        stmt = self._apply_ranges(stmt)
        return self._apply_flags(stmt)

    def _apply_location(self, stmt):
        """Filter by region, settlement and districts."""
        if self.region:
            stmt = stmt.where(_region_condition(self.region))
        if self.city:
            stmt = stmt.where(_city_condition(self.city))
        if self.district:
            stmt = stmt.where(Listing.district == self.district)
        if self.districts and (selected := csv_list(self.districts)):
            stmt = stmt.where(Listing.district.in_(selected))
        return stmt

    def _apply_property_types(self, stmt):
        """Filter by the selected property types, single or comma-separated."""
        types = csv_list(self.property_types)
        if self.property_type and self.property_type not in types:
            types.append(self.property_type)
        return stmt.where(Listing.property_type.in_(types)) if types else stmt

    def _apply_ranges(self, stmt):
        """Apply the minimum and maximum price, area, rooms and price per m²."""
        bounds = [
            (self.min_price, Listing.price_eur, operator.ge),
            (self.max_price, Listing.price_eur, operator.le),
            (self.min_area, Listing.area_m2, operator.ge),
            (self.max_area, Listing.area_m2, operator.le),
            (self.min_rooms, Listing.rooms, operator.ge),
            (self.max_rooms, Listing.rooms, operator.le),
            (self.max_price_per_m2, Listing.price_per_m2_eur, operator.le),
            (self.min_floor, Listing.floor, operator.ge),
            (self.max_floor, Listing.floor, operator.le),
            (self.min_year, Listing.year_built, operator.ge),
            (self.max_year, Listing.year_built, operator.le),
        ]
        for value, column, compare in bounds:
            if value is not None:
                stmt = stmt.where(compare(column, value))
        return stmt

    def _apply_flags(self, stmt):
        """Apply floor position, freshness, utilities and the source filters."""
        if self.not_ground_floor:
            # Ground floor is 0 or 1 depending on the portal; both count.
            stmt = stmt.where(Listing.floor > 1)
        if self.not_top_floor:
            stmt = stmt.where(
                Listing.floor.is_not(None),
                Listing.total_floors.is_not(None),
                Listing.floor < Listing.total_floors,
            )
        if self.posted_within_days:
            cutoff = _days_ago(self.posted_within_days)
            # Sources that print no date fall back to when Dropkeep first saw the ad.
            stmt = stmt.where(sa.func.coalesce(Listing.posted_at, Listing.first_seen_at) >= cutoff)
        if self.reduced_within_days:
            cutoff = _days_ago(self.reduced_within_days)
            higher_before = (
                sa.select(PricePoint.id)
                .where(
                    PricePoint.listing_id == Listing.id,
                    PricePoint.observed_at >= cutoff,
                    PricePoint.price_eur > Listing.price_eur,
                )
                .exists()
            )
            stmt = stmt.where(Listing.last_price_change_at >= cutoff, higher_before)
        if self.has_water:
            stmt = stmt.where(Listing.attrs["has_water"].as_boolean().is_(True))
        if self.has_electricity:
            stmt = stmt.where(Listing.attrs["has_electricity"].as_boolean().is_(True))
        if self.source_id:
            stmt = stmt.where(Listing.source_id == self.source_id)
        if ids := [int(v) for v in csv_list(self.source_ids) if v.isdigit()]:
            stmt = stmt.where(Listing.source_id.in_(ids))
        return stmt


def _days_ago(days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)


def _region_condition(region: str):
    """Match a stored region, or infer it from the city and location text."""
    known_region = Listing.attrs["region"].as_string()
    inferred_region = sa.or_(
        Listing.city.in_([f"област {region}", f"{region} област"]),
        Listing.location.ilike(f"%област {region},%"),
        Listing.location.ilike(f"%област {region}"),
        Listing.location.ilike(f"%{region} област%"),
        Listing.city == region,
    )
    return sa.or_(known_region == region, sa.and_(known_region.is_(None), inferred_region))


def _city_condition(city_name: str):
    """Match a settlement under its common spellings and prefixes."""
    from dropkeep.core.places import area_key

    city = area_key(city_name)
    names = {city_name, city, city.title(), city.upper()}
    variants = [
        f"{prefix}{name}"
        for name in names
        for prefix in ("", "с. ", "с.", "гр. ", "гр.", "град ", "село ")
    ]
    return sa.or_(
        Listing.city.in_(variants),
        sa.and_(
            sa.or_(Listing.city.like("област %"), Listing.city.like("% област")),
            Listing.district.in_(variants),
        ),
    )


ListingQuery = Annotated[ListingFilters, Depends()]
_LISTING_ORDER = {
    "newest": Listing.first_seen_at.desc(),
    "posted": sa.func.coalesce(Listing.posted_at, Listing.first_seen_at).desc(),
    "price_asc": Listing.price_eur.asc().nulls_last(),
    "price_desc": Listing.price_eur.desc().nulls_last(),
    # Listings without an area have no €/m²; SQLite would sort them first.
    "ppm_asc": Listing.price_per_m2_eur.asc().nulls_last(),
}
SortParam = Annotated[str, Query(pattern="^(newest|posted|price_asc|price_desc|ppm_asc)$")]


@router.get("/listings", response_model=list[ListingOut])
async def list_listings(
    session: Session,
    paging: Paging,
    filters: ListingQuery,
    sort: SortParam = "newest",
):
    stmt = filters.apply(sa.select(Listing))
    stmt = stmt.order_by(_LISTING_ORDER[sort]).limit(paging.limit).offset(paging.offset)
    return list((await session.execute(stmt)).scalars())


@router.get("/listing-map")
async def listing_map(
    session: Session,
    filters: ListingQuery,
    sort: SortParam = "newest",
    limit: Annotated[int, Query(ge=1, le=20000)] = 10000,
) -> dict[str, Any]:
    """Every matching listing grouped by the area its advert names.

    Points are area centres (neighbourhood, quarter or village), never exact
    addresses. Listings that only name their city sit at the city centre.
    """
    from dropkeep.core.places import locate_listing

    columns = (
        Listing.id,
        Listing.title,
        Listing.price_eur,
        Listing.area_m2,
        Listing.rooms,
        Listing.city,
        Listing.district,
        Listing.location,
        Listing.property_type,
    )
    stmt = filters.apply(sa.select(*columns)).order_by(_LISTING_ORDER[sort]).limit(limit)
    rows = (await session.execute(stmt)).all()
    groups: dict[str, dict[str, Any]] = {}
    for row in rows:
        spot = locate_listing(row.city, row.district, row.location, row.title)
        if spot is None:
            continue
        group = groups.get(spot.key)
        if group is None:
            group = groups[spot.key] = {
                "key": spot.key,
                "city": spot.city,
                "area": spot.area,
                "precision": "area" if spot.area else "city",
                "lat": spot.lat,
                "lon": spot.lon,
                "count": 0,
                "min_price": None,
                "max_price": None,
                "districts": [],
                "items": [],
            }
        group["count"] += 1
        if row.price_eur is not None:
            group["min_price"] = min(
                filter(None, [group["min_price"], row.price_eur]), default=None
            )
            group["max_price"] = max(
                filter(None, [group["max_price"], row.price_eur]), default=None
            )
        if row.district and row.district not in group["districts"] and len(group["districts"]) < 20:
            group["districts"].append(row.district)
        if len(group["items"]) < 6:
            group["items"].append(
                {
                    "id": row.id,
                    "title": row.title,
                    "price_eur": row.price_eur,
                    "area_m2": row.area_m2,
                    "rooms": row.rooms,
                    "property_type": row.property_type,
                }
            )
    placed = sum(group["count"] for group in groups.values())
    return {"total": len(rows), "placed": placed, "groups": list(groups.values())}


@router.get("/property-locations")
async def property_locations(region: str | None = None):
    from dropkeep.core.property_locations import REGIONS, settlements

    if region and region not in REGIONS:
        raise HTTPException(422, "Unknown Bulgarian region")
    try:
        cities = await settlements(region) if region else []
    except ValueError as exc:
        raise HTTPException(503, str(exc)) from exc
    return {"regions": sorted(REGIONS), "cities": cities}


@router.get("/listing-facets")
async def listing_facets(
    session: Session,
    kind: str = ListingKind.REAL_ESTATE.value,
    city: str | None = None,
    region: str | None = None,
):
    """Filter choices, including supported cities with no collected rows yet."""

    async def distinct(column, *, city_scoped: bool = False):
        stmt = (
            sa.select(column, sa.func.count())
            .where(
                Listing.kind == kind,
                column.is_not(None),
                Listing.status == ListingStatus.ACTIVE.value,
            )
            .group_by(column)
            .order_by(sa.func.count().desc())
            .limit(200)
        )
        if city_scoped and (city or region):
            stmt = ListingFilters(city=city, region=region).apply(stmt)
        return [
            {"value": value, "count": count} for value, count in (await session.execute(stmt)).all()
        ]

    cities = await distinct(Listing.city)
    if kind == ListingKind.REAL_ESTATE.value:
        from dropkeep.adapters._bg_realestate import PROPERTY_TYPES, SUPPORTED_CITIES

        counts = {item["value"].casefold(): item["count"] for item in cities}
        cities = [
            {"value": name, "count": counts.get(name.casefold(), 0)}
            for name in sorted(set(SUPPORTED_CITIES) | {item["value"] for item in cities})
        ]
        property_types = [
            {"value": value, "label": label, "count": 0} for value, label in PROPERTY_TYPES
        ]
    else:
        property_types = await distinct(Listing.property_type)
    return {
        "cities": cities,
        "districts": await distinct(Listing.district, city_scoped=True),
        "property_types": property_types,
    }


@router.get("/listings/collect/stream")
async def stream_listing_collection(
    session: Session,
    criteria: str,
    source_id: int | None = None,
    source_ids: str | None = None,
):
    """Collect properties with observable AI and per-source progress."""
    try:
        filters = Filters.model_validate_json(criteria)
    except ValueError as exc:
        raise HTTPException(422, "Invalid property criteria") from exc
    if not filters.city and not filters.region:
        raise HTTPException(400, "Choose a region or settlement before refreshing property sources")

    async def publish():
        from dropkeep.llm.client import llm
        from dropkeep.tasks.runner import run_source

        yield {
            "event": "progress",
            "data": json.dumps(
                {
                    "stage": "preparing",
                    "status": "active",
                    "label": f"Preparing property search in {filters.city or filters.region}",
                    "detail": "Resolving enabled portals and structured filters",
                }
            ),
        }

        source_stmt = sa.select(Source.slug, Source.name).where(
            Source.kind == SourceKind.REAL_ESTATE.value,
            Source.enabled.is_(True),
        )
        if source_id is not None:
            source_stmt = source_stmt.where(Source.id == source_id)
        if ids := [int(v) for v in csv_list(source_ids) if v.isdigit()]:
            source_stmt = source_stmt.where(Source.id.in_(ids))
        targets = [
            {"slug": slug, "name": name}
            for slug, name in (await session.execute(source_stmt)).all()
        ]
        if not targets:
            yield {
                "event": "failed",
                "data": json.dumps({"error": "No real-estate sources are enabled"}),
            }
            return

        ai_available = await llm.available()
        yield {
            "event": "ai",
            "data": json.dumps(
                {
                    "available": ai_available,
                    "provider": llm.provider if ai_available else None,
                    "label": (
                        "AI enrichment is ready"
                        if ai_available
                        else "Using deterministic property extraction"
                    ),
                    "detail": (
                        "Detailed adverts will be checked for area, rooms, floor, year, and location"
                        if ai_available
                        else "Local AI is unavailable; portal fields and Bulgarian text rules remain active"
                    ),
                }
            ),
        }
        yield {"event": "start", "data": json.dumps({"sources": targets})}

        async def guarded(target: dict[str, str]):
            try:
                return await run_source(
                    target["slug"],
                    filters=filters,
                    trigger="manual",
                    use_search=False,
                )
            except Exception as exc:  # noqa: BLE001 - report one failed source to the stream
                logger.exception("Listing collection failed for {}", target["slug"])
                return {
                    "source": target["slug"],
                    "status": "error",
                    "found": 0,
                    "new": 0,
                    "changed": 0,
                    "error": f"{type(exc).__name__}: {exc}",
                }

        tasks = [asyncio.create_task(guarded(target)) for target in targets]
        totals = {"found": 0, "new": 0, "changed": 0}
        try:
            for completed in asyncio.as_completed(tasks):
                result = await completed
                for key in totals:
                    totals[key] += int(result.get(key, 0))
                yield {"event": "source", "data": json.dumps(result)}
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()

        yield {"event": "done", "data": json.dumps(totals)}

    return EventSourceResponse(publish())


@router.get("/listings/{listing_id}")
async def get_listing(session: Session, listing_id: int) -> dict[str, Any]:
    listing = await session.get(Listing, listing_id)
    if listing is None:
        raise HTTPException(404, "Listing not found")
    source = await session.get(Source, listing.source_id)
    from dropkeep.core.places import locate_listing

    spot = locate_listing(listing.city, listing.district, listing.location, listing.title)
    return {
        "listing": ListingOut.model_validate(listing).model_dump(mode="json"),
        "area": {"city": spot.city, "area": spot.area} if spot else None,
        "source": {"slug": source.slug, "name": source.name} if source else None,
        "history": await listing_history(session, listing_id),
        "deal": await score_listing_deal(session, listing),
    }
