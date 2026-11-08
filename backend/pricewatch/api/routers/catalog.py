"""Products, offers and listings."""

from __future__ import annotations

import asyncio
import json
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sse_starlette.sse import EventSourceResponse

from pricewatch.analytics.queries import listing_history, product_history, score_listing_deal
from pricewatch.api.deps import Auth, Paging, Session, csv_list, title_words
from pricewatch.core.currency import to_eur
from pricewatch.core.enums import ListingKind, ListingStatus, SourceKind, WatchType
from pricewatch.core.models import (
    Listing,
    MatchCandidate,
    Offer,
    PricePoint,
    Product,
    Source,
    Watch,
)
from pricewatch.core.schemas import (
    Filters,
    ListingOut,
    MatchCandidateOut,
    OfferOut,
    ProductDetail,
    ProductOut,
)
from pricewatch.core.text import normalize

router = APIRouter(tags=["catalog"], dependencies=[Auth])


class TrackUrlRequest(BaseModel):
    url: str
    name: str | None = None
    target_price_eur: float | None = Field(default=None, ge=0)
    notify_on: str = "any_drop"
    drop_threshold_pct: float = Field(default=5.0, ge=0, le=100)
    check_interval_minutes: int = Field(default=240, ge=15, le=10080)

    @field_validator("url")
    @classmethod
    def valid_url(cls, value: str) -> str:
        value = value.strip()
        if not value.startswith(("http://", "https://")):
            raise ValueError("Enter a full http(s) URL")
        return value

    @field_validator("notify_on")
    @classmethod
    def valid_notify_mode(cls, value: str) -> str:
        if value not in {"any_drop", "below_target", "restock"}:
            raise ValueError("Unsupported notification mode")
        return value


@router.post("/track-url")
async def track_url(session: Session, payload: TrackUrlRequest) -> dict[str, Any]:
    """Resolve a supported product/listing URL, persist it and create a watch."""
    from pricewatch.adapters.base import adapter_for_url
    from pricewatch.llm.matching import match_offer
    from pricewatch.scraping import pipeline
    from pricewatch.tasks.runner import sync_sources

    adapter = adapter_for_url(payload.url)
    if adapter is None:
        raise HTTPException(400, "No adapter supports this site yet")
    source = (
        await session.execute(sa.select(Source).where(Source.slug == adapter.slug))
    ).scalar_one_or_none()
    if source is None:
        await sync_sources(session)
        source = (
            await session.execute(sa.select(Source).where(Source.slug == adapter.slug))
        ).scalar_one_or_none()
    if source is None:
        raise HTTPException(409, "The adapter exists but its source is not registered")
    try:
        with adapter.fetch_config(source.default_tier, source.cache_ttl_seconds):
            item = await adapter.suggest_from_url(payload.url)
    except Exception as exc:
        raise HTTPException(502, f"Could not read this page: {exc}") from exc
    if item is None:
        raise HTTPException(422, "The page was fetched but no product or listing could be extracted")

    stats = await pipeline.ingest(session, source, [item], adapter.listing_kind)
    if adapter.listing_kind is not None:
        listing_id = next((event.listing_id for event in stats.events if event.listing_id), None)
        if listing_id is None:
            listing_id = (
                await session.execute(
                    sa.select(Listing.id).where(
                        Listing.source_id == source.id, Listing.external_id == item.external_id
                    )
                )
            ).scalar_one_or_none()
        candidates = (
            await session.execute(
                sa.select(Watch).where(
                    Watch.type == WatchType.SEARCH.value,
                    Watch.query == item.title[:120],
                )
            )
        ).scalars()
        existing = next((candidate for candidate in candidates if candidate.source_ids == [source.id]), None)
        watch = existing or Watch(
            type=WatchType.SEARCH.value,
            name=payload.name or item.title[:120],
            query=item.title[:120],
            source_ids=[source.id],
            criteria={"condition": item.condition.value},
        )
        if existing is None:
            session.add(watch)
        watch.check_interval_minutes = payload.check_interval_minutes
        watch.drop_threshold_pct = payload.drop_threshold_pct
        watch.enabled = True
        if payload.name:
            watch.name = payload.name
        await session.commit()
        return {
            "kind": "listing",
            "created": existing is None,
            "watch_id": watch.id,
            "listing_id": listing_id,
            "title": item.title,
            "price_eur": float(to_eur(item.price, item.currency)) if item.price is not None else None,
        }

    offer_id = next((event.offer_id for event in stats.events if event.offer_id), None)
    if offer_id is None:
        offer_id = (
            await session.execute(
                sa.select(Offer.id).where(
                    Offer.source_id == source.id, Offer.external_id == item.external_id
                )
            )
        ).scalar_one_or_none()
    offer = await session.get(Offer, offer_id) if offer_id else None
    if offer is None:
        raise HTTPException(500, "The offer could not be stored")
    if offer.product_id is None:
        await match_offer(session, offer)
    product = await session.get(Product, offer.product_id)
    if product is None:
        raise HTTPException(500, "The offer could not be matched to a product")

    existing = (
        await session.execute(
            sa.select(Watch).where(
                Watch.type == WatchType.PRODUCT.value, Watch.product_id == product.id
            )
        )
    ).scalars().first()
    watch = existing or Watch(type=WatchType.PRODUCT.value, product_id=product.id, name=product.title[:120])
    if existing is None:
        session.add(watch)
    if payload.name:
        watch.name = payload.name
    watch.target_price_eur = payload.target_price_eur
    watch.notify_on = payload.notify_on
    watch.drop_threshold_pct = payload.drop_threshold_pct
    watch.check_interval_minutes = payload.check_interval_minutes
    watch.enabled = True
    await session.commit()
    return {
        "kind": "product",
        "created": existing is None,
        "watch_id": watch.id,
        "product_id": product.id,
        "offer_id": offer.id,
        "title": product.title,
        "price_eur": offer.landed_eur,
    }


# --------------------------------------------------------------------------
# Products
# --------------------------------------------------------------------------
@router.get("/products", response_model=list[ProductOut])
async def list_products(
    session: Session, paging: Paging, q: str | None = None, watched: bool = False
):
    stmt = sa.select(Product)
    if (match := title_words(Product.normalized_title, q)) is not None:
        stmt = stmt.where(match)
    if watched:
        from pricewatch.core.models import Watch

        stmt = stmt.where(
            Product.id.in_(sa.select(Watch.product_id).where(Watch.product_id.is_not(None)))
        )
    stmt = stmt.order_by(Product.updated_at.desc()).limit(paging.limit).offset(paging.offset)
    return list((await session.execute(stmt)).scalars())


@router.get("/products/{product_id}", response_model=ProductDetail)
async def get_product(session: Session, product_id: int):
    product = await session.get(Product, product_id)
    if product is None:
        raise HTTPException(404, "Product not found")

    offers = list(
        (
            await session.execute(
                sa.select(Offer)
                .where(Offer.product_id == product_id)
                .order_by(Offer.current_price_eur.is_(None), Offer.landed_eur)
            )
        ).scalars()
    )
    prices = [o.landed_eur for o in offers if o.landed_eur is not None and o.in_stock]
    extremes = (
        await session.execute(
            sa.select(
                sa.func.min(PricePoint.landed_eur),
                sa.func.max(PricePoint.landed_eur),
            )
            .join(Offer, Offer.id == PricePoint.offer_id)
            .where(
                Offer.product_id == product_id,
                PricePoint.price_eur.is_not(None),
                PricePoint.in_stock.is_(True),
            )
        )
    ).one()

    # Built from ProductOut, not the ORM row: validating the row would read the
    # lazy `product.offers` relationship, which raises MissingGreenlet under the
    # async session (every product page returned 500).
    return ProductDetail(
        **ProductOut.model_validate(product).model_dump(),
        offers=[OfferOut.model_validate(o) for o in offers],
        best_price_eur=min(prices) if prices else None,
        lowest_ever_eur=extremes[0],
        highest_ever_eur=extremes[1],
    )


@router.get("/products/{product_id}/history")
async def get_product_history(session: Session, product_id: int, range: str = "3m"):
    if await session.get(Product, product_id) is None:
        raise HTTPException(404, "Product not found")
    return await product_history(session, product_id, range)


@router.post("/offers/{offer_id}/detach")
async def detach_offer(session: Session, offer_id: int) -> dict[str, Any]:
    """Split an offer onto its own product (undo a bad match)."""
    offer = await session.get(Offer, offer_id)
    if offer is None:
        raise HTTPException(404, "Offer not found")
    product = Product(
        title=offer.title,
        normalized_title=normalize(offer.title),
        image_url=offer.image_url,
        embedding=offer.embedding,
    )
    session.add(product)
    await session.flush()
    offer.product_id = product.id
    await session.commit()
    return {"product_id": product.id}


# --------------------------------------------------------------------------
# Match review queue
# --------------------------------------------------------------------------
@router.get("/matches")
async def list_matches(session: Session, paging: Paging, status: str = "pending"):
    stmt = (
        sa.select(MatchCandidate, Offer, Product, Source.name, Source.kind)
        .join(Offer, Offer.id == MatchCandidate.offer_id)
        .join(Product, Product.id == MatchCandidate.product_id)
        .join(Source, Source.id == Offer.source_id)
        .where(MatchCandidate.status == status)
        .order_by(MatchCandidate.similarity.desc())
        .limit(paging.limit)
        .offset(paging.offset)
    )
    rows = list((await session.execute(stmt)).all())
    product_ids = {candidate.product_id for candidate, _, _, _, _ in rows}
    product_offers: dict[int, list[dict[str, Any]]] = {product_id: [] for product_id in product_ids}
    if product_ids:
        landed = Offer.landed_eur
        offer_rows = (
            await session.execute(
                sa.select(Offer, Source.name)
                .join(Source, Source.id == Offer.source_id)
                .where(Offer.product_id.in_(product_ids), Offer.is_active.is_(True))
                .order_by(landed.asc())
            )
        ).all()
        for offer, source_name in offer_rows:
            product_offers[offer.product_id].append(
                {
                    "id": offer.id,
                    "title": offer.title,
                    "url": offer.url,
                    "source_name": source_name,
                    "price_eur": offer.landed_eur,
                }
            )

    return [
        {
            **MatchCandidateOut.model_validate(candidate).model_dump(mode="json"),
            "offer": {
                "title": offer.title,
                "url": offer.url,
                "image_url": offer.image_url,
                "source_name": source_name,
                "source_kind": source_kind,
                "seller": offer.seller,
                "price_eur": offer.landed_eur,
                "condition": offer.condition,
            },
            "product": {
                "id": product.id,
                "title": product.title,
                "image_url": product.image_url,
                "best_price_eur": min(
                    (
                        item["price_eur"]
                        for item in product_offers[product.id]
                        if item["price_eur"] is not None
                    ),
                    default=None,
                ),
                "offer_count": len(product_offers[product.id]),
                "offers": product_offers[product.id][:3],
            },
        }
        for candidate, offer, product, source_name, source_kind in rows
    ]


@router.post("/matches/{match_id}/{decision}")
async def decide_match(session: Session, match_id: int, decision: str) -> dict[str, Any]:
    if decision not in ("approve", "reject"):
        raise HTTPException(400, "decision must be 'approve' or 'reject'")
    candidate = await session.get(MatchCandidate, match_id)
    if candidate is None:
        raise HTTPException(404, "Match not found")

    if decision == "approve":
        offer = await session.get(Offer, candidate.offer_id)
        if offer is not None:
            orphan = offer.product_id if offer.product_id != candidate.product_id else None
            offer.product_id = candidate.product_id
            # Clean up the placeholder product the offer used to sit alone on.
            if orphan:
                await session.execute(
                    sa.update(Watch)
                    .where(Watch.product_id == orphan)
                    .values(product_id=candidate.product_id)
                )
                remaining = (
                    await session.execute(
                        sa.select(sa.func.count()).select_from(Offer).where(Offer.product_id == orphan)
                    )
                ).scalar_one()
                if remaining == 0:
                    stale = await session.get(Product, orphan)
                    if stale is not None:
                        await session.delete(stale)
        candidate.status = "approved"
    else:
        offer = await session.get(Offer, candidate.offer_id)
        if offer is not None and offer.product_id is None:
            standalone = Product(
                title=offer.title,
                normalized_title=normalize(offer.title),
                image_url=offer.image_url,
                embedding=offer.embedding,
                attrs={"price_hint_eur": offer.current_price_eur}
                if offer.current_price_eur
                else {},
            )
            session.add(standalone)
            await session.flush()
            offer.product_id = standalone.id
        candidate.status = "rejected"
    await session.commit()
    return {"status": candidate.status}


# --------------------------------------------------------------------------
# Listings
# --------------------------------------------------------------------------
class ListingFilters:
    """Query filters shared by the listing list and the listing map."""

    def __init__(
        self,
        kind: str | None = None,
        q: str | None = None,
        city: str | None = None,
        region: str | None = None,
        district: str | None = None,
        districts: str | None = None,
        property_type: str | None = None,
        property_types: Annotated[str | None, Query(description="Comma-separated property types")] = None,
        min_price: float | None = None,
        max_price: float | None = None,
        min_area: float | None = None,
        max_area: float | None = None,
        min_rooms: int | None = None,
        max_rooms: int | None = None,
        max_price_per_m2: float | None = None,
        has_water: bool = False,
        has_electricity: bool = False,
        source_id: int | None = None,
        include_duplicates: bool = False,
    ):
        self.__dict__.update(locals())
        del self.__dict__["self"]

    def apply(self, stmt):
        stmt = stmt.where(Listing.status == ListingStatus.ACTIVE.value)
        if not self.include_duplicates:
            stmt = stmt.where(Listing.duplicate_of_id.is_(None))
        if self.kind:
            stmt = stmt.where(Listing.kind == self.kind)
        if (match := title_words(Listing.normalized_title, self.q)) is not None:
            stmt = stmt.where(match)
        if self.region:
            region = self.region
            known_region = Listing.attrs["region"].as_string()
            inferred_region = sa.or_(
                Listing.city.in_([f"област {region}", f"{region} област"]),
                Listing.location.ilike(f"%област {region},%"),
                Listing.location.ilike(f"%област {region}"),
                Listing.location.ilike(f"%{region} област%"),
                Listing.city == region,
            )
            stmt = stmt.where(sa.or_(known_region == region, sa.and_(known_region.is_(None), inferred_region)))
        if self.city:
            from pricewatch.core.places import area_key
            city = area_key(self.city)
            names = {self.city, city, city.title(), city.upper()}
            variants = [f"{prefix}{name}" for name in names for prefix in ("", "с. ", "с.", "гр. ", "гр.", "град ", "село ")]
            stmt = stmt.where(sa.or_(
                Listing.city.in_(variants),
                sa.and_(sa.or_(Listing.city.like("област %"), Listing.city.like("% област")), Listing.district.in_(variants)),
            ))
        if self.district:
            stmt = stmt.where(Listing.district == self.district)
        if self.districts:
            selected = csv_list(self.districts)
            if selected:
                stmt = stmt.where(Listing.district.in_(selected))
        types = csv_list(self.property_types)
        if self.property_type and self.property_type not in types:
            types.append(self.property_type)
        if types:
            stmt = stmt.where(Listing.property_type.in_(types))
        if self.min_price is not None:
            stmt = stmt.where(Listing.price_eur >= self.min_price)
        if self.max_price is not None:
            stmt = stmt.where(Listing.price_eur <= self.max_price)
        if self.min_area is not None:
            stmt = stmt.where(Listing.area_m2 >= self.min_area)
        if self.max_area is not None:
            stmt = stmt.where(Listing.area_m2 <= self.max_area)
        if self.min_rooms is not None:
            stmt = stmt.where(Listing.rooms >= self.min_rooms)
        if self.max_rooms is not None:
            stmt = stmt.where(Listing.rooms <= self.max_rooms)
        if self.max_price_per_m2 is not None:
            stmt = stmt.where(Listing.price_per_m2_eur <= self.max_price_per_m2)
        if self.has_water:
            stmt = stmt.where(Listing.attrs["has_water"].as_boolean().is_(True))
        if self.has_electricity:
            stmt = stmt.where(Listing.attrs["has_electricity"].as_boolean().is_(True))
        if self.source_id:
            stmt = stmt.where(Listing.source_id == self.source_id)
        return stmt


ListingQuery = Annotated[ListingFilters, Depends()]
_LISTING_ORDER = {
    "newest": Listing.first_seen_at.desc(),
    "price_asc": Listing.price_eur.asc().nulls_last(),
    "price_desc": Listing.price_eur.desc().nulls_last(),
    # Listings without an area have no €/m²; SQLite would sort them first.
    "ppm_asc": Listing.price_per_m2_eur.asc().nulls_last(),
}
SortParam = Annotated[str, Query(pattern="^(newest|price_asc|price_desc|ppm_asc)$")]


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
    from pricewatch.core.places import locate_listing

    columns = (
        Listing.id, Listing.title, Listing.price_eur, Listing.area_m2, Listing.rooms,
        Listing.city, Listing.district, Listing.location, Listing.property_type,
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
                "key": spot.key, "city": spot.city, "area": spot.area,
                "precision": "area" if spot.area else "city",
                "lat": spot.lat, "lon": spot.lon, "count": 0,
                "min_price": None, "max_price": None, "districts": [], "items": [],
            }
        group["count"] += 1
        if row.price_eur is not None:
            group["min_price"] = min(filter(None, [group["min_price"], row.price_eur]), default=None)
            group["max_price"] = max(filter(None, [group["max_price"], row.price_eur]), default=None)
        if row.district and row.district not in group["districts"] and len(group["districts"]) < 20:
            group["districts"].append(row.district)
        if len(group["items"]) < 6:
            group["items"].append({
                "id": row.id, "title": row.title, "price_eur": row.price_eur,
                "area_m2": row.area_m2, "rooms": row.rooms, "property_type": row.property_type,
            })
    placed = sum(group["count"] for group in groups.values())
    return {"total": len(rows), "placed": placed, "groups": list(groups.values())}


@router.get("/property-locations")
async def property_locations(region: str | None = None):
    from pricewatch.core.property_locations import REGIONS, settlements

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
            .where(Listing.kind == kind, column.is_not(None), Listing.status == ListingStatus.ACTIVE.value)
            .group_by(column)
            .order_by(sa.func.count().desc())
            .limit(200)
        )
        if city_scoped and (city or region):
            stmt = ListingFilters(city=city, region=region).apply(stmt)
        return [{"value": value, "count": count} for value, count in (await session.execute(stmt)).all()]

    cities = await distinct(Listing.city)
    if kind == ListingKind.REAL_ESTATE.value:
        from pricewatch.adapters._bg_realestate import PROPERTY_TYPES, SUPPORTED_CITIES

        counts = {item["value"].casefold(): item["count"] for item in cities}
        cities = [
            {"value": name, "count": counts.get(name.casefold(), 0)}
            for name in sorted(set(SUPPORTED_CITIES) | {item["value"] for item in cities})
        ]
        property_types = [{"value": value, "label": label, "count": 0} for value, label in PROPERTY_TYPES]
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
):
    """Collect properties with observable AI and per-source progress."""
    try:
        filters = Filters.model_validate_json(criteria)
    except ValueError as exc:
        raise HTTPException(422, "Invalid property criteria") from exc
    if not filters.city and not filters.region:
        raise HTTPException(400, "Choose a region or settlement before refreshing property sources")

    async def publish():
        from pricewatch.llm.client import llm
        from pricewatch.tasks.runner import run_source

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
            except Exception as exc:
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
    from pricewatch.core.places import locate_listing

    spot = locate_listing(listing.city, listing.district, listing.location, listing.title)
    return {
        "listing": ListingOut.model_validate(listing).model_dump(mode="json"),
        "area": {"city": spot.city, "area": spot.area} if spot else None,
        "source": {"slug": source.slug, "name": source.name} if source else None,
        "history": await listing_history(session, listing_id),
        "deal": await score_listing_deal(session, listing),
    }


async def _history_csv(session, subject_id: int, kind: str):
    import csv
    import io

    from fastapi.responses import Response

    model = Product if kind == 'product' else Listing
    if await session.get(model, subject_id) is None:
        raise HTTPException(404, 'Subject not found')
    stmt = sa.select(PricePoint, Source.name)
    if kind == 'product':
        stmt = stmt.join(Offer, Offer.id == PricePoint.offer_id).join(Source, Source.id == Offer.source_id).where(Offer.product_id == subject_id)
    else:
        stmt = stmt.join(Listing, Listing.id == PricePoint.listing_id).join(Source, Source.id == Listing.source_id).where(Listing.id == subject_id)
    rows = (await session.execute(stmt.order_by(PricePoint.observed_at, PricePoint.id))).all()
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(['observed_at', 'source', 'offer_id', 'listing_id', 'price', 'currency', 'price_eur', 'shipping_eur', 'in_stock', 'area_m2'])
    for point, source_name in rows:
        # Prevent source names from becoming spreadsheet formulas.
        safe_name = "'" + source_name if source_name.lstrip().startswith(('=', '+', '-', '@')) else source_name
        writer.writerow([point.observed_at.isoformat(), safe_name, point.offer_id, point.listing_id,
                         point.price, point.currency, point.price_eur, point.shipping_eur, point.in_stock, point.area_m2])
    return Response(output.getvalue(), media_type='text/csv', headers={
        'Content-Disposition': f'attachment; filename="{kind}-{subject_id}-history.csv"',
        'Cache-Control': 'no-store',
    })


@router.get('/products/{product_id}/history.csv')
async def export_product_history(session: Session, product_id: int):
    return await _history_csv(session, product_id, 'product')


@router.get('/listings/{listing_id}/history.csv')
async def export_listing_history(session: Session, listing_id: int):
    return await _history_csv(session, listing_id, 'listing')


