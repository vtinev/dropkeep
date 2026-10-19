"""Products, offers and listings."""

from __future__ import annotations

import asyncio
import json
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sse_starlette.sse import EventSourceResponse

from pricewatch.analytics.queries import listing_history, product_history, score_listing_deal
from pricewatch.api.deps import Auth, Paging, Session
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
        "price_eur": (
            offer.current_price_eur + (offer.shipping_eur or 0)
            if offer.current_price_eur is not None
            else None
        ),
    }


# --------------------------------------------------------------------------
# Products
# --------------------------------------------------------------------------
@router.get("/products", response_model=list[ProductOut])
async def list_products(
    session: Session, paging: Paging, q: str | None = None, watched: bool = False
):
    stmt = sa.select(Product)
    if q:
        words = normalize(q).split()[:4]
        if words:
            stmt = stmt.where(sa.and_(*[Product.normalized_title.contains(w) for w in words]))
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

    landed = Offer.current_price_eur + sa.func.coalesce(Offer.shipping_eur, 0)
    offers = list(
        (
            await session.execute(
                sa.select(Offer)
                .where(Offer.product_id == product_id)
                .order_by(Offer.current_price_eur.is_(None), landed)
            )
        ).scalars()
    )
    prices = [
        o.current_price_eur + (o.shipping_eur or 0)
        for o in offers
        if o.current_price_eur is not None and o.in_stock
    ]
    extremes = (
        await session.execute(
            sa.select(
                sa.func.min(
                    PricePoint.price_eur + sa.func.coalesce(PricePoint.shipping_eur, 0)
                ),
                sa.func.max(
                    PricePoint.price_eur + sa.func.coalesce(PricePoint.shipping_eur, 0)
                ),
            )
            .join(Offer, Offer.id == PricePoint.offer_id)
            .where(
                Offer.product_id == product_id,
                PricePoint.price_eur.is_not(None),
                PricePoint.in_stock.is_(True),
            )
        )
    ).one()

    detail = ProductDetail.model_validate(product)
    detail.offers = [OfferOut.model_validate(o) for o in offers]
    detail.best_price_eur = min(prices) if prices else None
    detail.lowest_ever_eur = extremes[0]
    detail.highest_ever_eur = extremes[1]
    return detail


@router.get("/products/{product_id}/history")
async def get_product_history(session: Session, product_id: int, range: str = "3m"):
    if await session.get(Product, product_id) is None:
        raise HTTPException(404, "Product not found")
    return await product_history(session, product_id, range)


@router.post("/products/{product_id}/merge/{other_id}")
async def merge_products(session: Session, product_id: int, other_id: int) -> dict[str, Any]:
    """Move every offer from `other_id` onto `product_id` and delete the source."""
    target, other = await session.get(Product, product_id), await session.get(Product, other_id)
    if target is None or other is None:
        raise HTTPException(404, "Product not found")
    if product_id == other_id:
        raise HTTPException(400, "Cannot merge a product into itself")

    moved = (
        await session.execute(
            sa.update(Offer).where(Offer.product_id == other_id).values(product_id=product_id)
        )
    ).rowcount
    watches_moved = (
        await session.execute(
            sa.update(Watch).where(Watch.product_id == other_id).values(product_id=product_id)
        )
    ).rowcount
    await session.delete(other)
    await session.commit()
    return {"merged": True, "offers_moved": moved, "watches_moved": watches_moved}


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
        landed = Offer.current_price_eur + sa.func.coalesce(Offer.shipping_eur, 0)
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
                    "price_eur": (
                        offer.current_price_eur + (offer.shipping_eur or 0)
                        if offer.current_price_eur is not None
                        else None
                    ),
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
                "price_eur": (
                    offer.current_price_eur + (offer.shipping_eur or 0)
                    if offer.current_price_eur is not None
                    else None
                ),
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
@router.get("/listings", response_model=list[ListingOut])
async def list_listings(
    session: Session,
    paging: Paging,
    kind: str | None = None,
    q: str | None = None,
    city: str | None = None,
    district: str | None = None,
    districts: str | None = None,
    property_type: str | None = None,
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
    sort: Annotated[str, Query(pattern="^(newest|price_asc|price_desc|ppm_asc)$")] = "newest",
):
    stmt = sa.select(Listing).where(Listing.status == ListingStatus.ACTIVE.value)
    if not include_duplicates:
        stmt = stmt.where(Listing.duplicate_of_id.is_(None))
    if kind:
        stmt = stmt.where(Listing.kind == kind)
    if q:
        words = normalize(q).split()[:4]
        if words:
            stmt = stmt.where(sa.and_(*[Listing.normalized_title.contains(w) for w in words]))
    if city:
        stmt = stmt.where(Listing.city == city)
    if district:
        stmt = stmt.where(Listing.district == district)
    if districts:
        selected_districts = [value.strip() for value in districts.split(",") if value.strip()]
        if selected_districts:
            stmt = stmt.where(Listing.district.in_(selected_districts))
    if property_type:
        stmt = stmt.where(Listing.property_type == property_type)
    if min_price is not None:
        stmt = stmt.where(Listing.price_eur >= min_price)
    if max_price is not None:
        stmt = stmt.where(Listing.price_eur <= max_price)
    if min_area is not None:
        stmt = stmt.where(Listing.area_m2 >= min_area)
    if max_area is not None:
        stmt = stmt.where(Listing.area_m2 <= max_area)
    if min_rooms is not None:
        stmt = stmt.where(Listing.rooms >= min_rooms)
    if max_rooms is not None:
        stmt = stmt.where(Listing.rooms <= max_rooms)
    if max_price_per_m2 is not None:
        stmt = stmt.where(Listing.price_per_m2_eur <= max_price_per_m2)
    if has_water:
        stmt = stmt.where(Listing.attrs["has_water"].as_boolean().is_(True))
    if has_electricity:
        stmt = stmt.where(Listing.attrs["has_electricity"].as_boolean().is_(True))
    if source_id:
        stmt = stmt.where(Listing.source_id == source_id)

    order = {
        "newest": Listing.first_seen_at.desc(),
        "price_asc": Listing.price_eur.asc().nulls_last(),
        "price_desc": Listing.price_eur.desc().nulls_last(),
        # Listings without an area have no €/m²; SQLite would sort them first.
        "ppm_asc": Listing.price_per_m2_eur.asc().nulls_last(),
    }[sort]
    stmt = stmt.order_by(order).limit(paging.limit).offset(paging.offset)
    return list((await session.execute(stmt)).scalars())


@router.get("/listing-facets")
async def listing_facets(
    session: Session,
    kind: str = ListingKind.REAL_ESTATE.value,
    city: str | None = None,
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
        if city_scoped and city:
            stmt = stmt.where(Listing.city == city)
        return [{"value": value, "count": count} for value, count in (await session.execute(stmt)).all()]

    cities = await distinct(Listing.city)
    if kind == ListingKind.REAL_ESTATE.value:
        from pricewatch.adapters._bg_realestate import PROPERTY_TYPES, SUPPORTED_CITIES

        counts = {item["value"].casefold(): item["count"] for item in cities}
        cities = [
            {"value": name, "count": counts.get(name.casefold(), 0)} for name in SUPPORTED_CITIES
        ]
        property_types = [{"value": value, "label": label, "count": 0} for value, label in PROPERTY_TYPES]
    else:
        property_types = await distinct(Listing.property_type)
    return {
        "cities": cities,
        "districts": await distinct(Listing.district, city_scoped=True),
        "property_types": property_types,
    }


@router.post("/listings/collect")
async def collect_listings(
    session: Session, filters: Filters, source_id: int | None = None
) -> dict[str, Any]:
    """Refresh enabled real-estate sources for one explicit set of criteria."""
    if not filters.city:
        raise HTTPException(400, "Choose a city before refreshing property sources")
    source_stmt = sa.select(Source.slug).where(
        Source.kind == SourceKind.REAL_ESTATE.value,
        Source.enabled.is_(True),
    )
    if source_id is not None:
        source_stmt = source_stmt.where(Source.id == source_id)
    slugs = list(
        (
            await session.execute(source_stmt)
        ).scalars()
    )
    if not slugs:
        raise HTTPException(409, "No real-estate sources are enabled")

    from pricewatch.tasks.runner import run_property_refresh

    asyncio.create_task(run_property_refresh(slugs, filters))
    return {"started": True, "sources": slugs}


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
    if not filters.city:
        raise HTTPException(400, "Choose a city before refreshing property sources")

    async def publish():
        from pricewatch.llm.client import llm
        from pricewatch.tasks.runner import run_source

        yield {
            "event": "progress",
            "data": json.dumps(
                {
                    "stage": "preparing",
                    "status": "active",
                    "label": f"Preparing property search in {filters.city}",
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
    return {
        "listing": ListingOut.model_validate(listing).model_dump(mode="json"),
        "source": {"slug": source.slug, "name": source.name} if source else None,
        "history": await listing_history(session, listing_id),
        "deal": await score_listing_deal(session, listing),
    }
