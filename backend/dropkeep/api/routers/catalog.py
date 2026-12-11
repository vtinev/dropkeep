"""Products, offers and price-history exports. Listings are in `listings.py`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException
from loguru import logger
from pydantic import BaseModel, Field, field_validator

from dropkeep.analytics.queries import product_history
from dropkeep.api.deps import Auth, Paging, Session, title_words
from dropkeep.core.currency import to_eur
from dropkeep.core.enums import WatchType
from dropkeep.core.models import (
    Listing,
    Offer,
    PricePoint,
    Product,
    Source,
    Watch,
)
from dropkeep.core.schemas import (
    OfferOut,
    ProductDetail,
    ProductOut,
    RawItem,
)
from dropkeep.core.text import normalize

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from dropkeep.adapters.base import BaseAdapter
    from dropkeep.scraping.pipeline import IngestStats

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


async def _registered_source(session: AsyncSession, adapter: BaseAdapter) -> Source:
    """Return the source row for an adapter, registering sources once if it is missing."""
    from dropkeep.tasks.runner import sync_sources

    query = sa.select(Source).where(Source.slug == adapter.slug)
    source = (await session.execute(query)).scalar_one_or_none()
    if source is None:
        await sync_sources(session)
        source = (await session.execute(query)).scalar_one_or_none()
    if source is None:
        raise HTTPException(409, "The adapter exists but its source is not registered")
    return source


async def _read_tracked_item(adapter: BaseAdapter, source: Source, url: str) -> RawItem:
    """Fetch the page and extract one product or listing from it."""
    try:
        with adapter.fetch_config(source.default_tier, source.cache_ttl_seconds):
            item = await adapter.suggest_from_url(url)
    except Exception as exc:
        logger.warning("Store {} could not read the requested page", adapter.slug)
        raise HTTPException(502, f"Could not read this page: {exc}") from exc
    if item is None:
        raise HTTPException(
            422, "The page was fetched but no product or listing could be extracted"
        )
    return item


async def _track_listing(
    session: AsyncSession,
    source: Source,
    item: RawItem,
    stats: IngestStats,
    payload: TrackUrlRequest,
) -> dict[str, Any]:
    """Create or update the search watch that follows one listing."""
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
                Watch.type == WatchType.SEARCH.value, Watch.query == item.title[:120]
            )
        )
    ).scalars()
    existing = next(
        (candidate for candidate in candidates if candidate.source_ids == [source.id]), None
    )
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


async def _tracked_offer(
    session: AsyncSession, source: Source, item: RawItem, stats: IngestStats
) -> Offer:
    """Return the stored offer for the item."""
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
    return offer


async def _track_product(
    session: AsyncSession,
    source: Source,
    item: RawItem,
    stats: IngestStats,
    payload: TrackUrlRequest,
) -> dict[str, Any]:
    """Match the offer to a product and create or update that product's watch."""
    from dropkeep.llm.matching import match_offer

    offer = await _tracked_offer(session, source, item, stats)
    if offer.product_id is None:
        await match_offer(session, offer)
    product = await session.get(Product, offer.product_id)
    if product is None:
        raise HTTPException(500, "The offer could not be matched to a product")
    existing = (
        (
            await session.execute(
                sa.select(Watch).where(
                    Watch.type == WatchType.PRODUCT.value, Watch.product_id == product.id
                )
            )
        )
        .scalars()
        .first()
    )
    watch = existing or Watch(
        type=WatchType.PRODUCT.value, product_id=product.id, name=product.title[:120]
    )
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


@router.post("/track-url")
async def track_url(session: Session, payload: TrackUrlRequest) -> dict[str, Any]:
    """Resolve a supported product/listing URL, persist it and create a watch."""
    from dropkeep.adapters.base import adapter_for_url
    from dropkeep.scraping import pipeline

    adapter = adapter_for_url(payload.url)
    if adapter is None:
        raise HTTPException(
            400, "No installed store handles this address. Add the store under Sources first."
        )
    source = await _registered_source(session, adapter)
    item = await _read_tracked_item(adapter, source, payload.url)
    stats = await pipeline.ingest(session, source, [item], adapter.listing_kind)
    if adapter.listing_kind is not None:
        return await _track_listing(session, source, item, stats, payload)
    return await _track_product(session, source, item, stats, payload)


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
        from dropkeep.core.models import Watch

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


async def _history_csv(session, subject_id: int, kind: str):
    import csv
    import io

    from fastapi.responses import Response

    model = Product if kind == "product" else Listing
    if await session.get(model, subject_id) is None:
        raise HTTPException(404, "Subject not found")
    stmt = sa.select(PricePoint, Source.name)
    if kind == "product":
        stmt = (
            stmt.join(Offer, Offer.id == PricePoint.offer_id)
            .join(Source, Source.id == Offer.source_id)
            .where(Offer.product_id == subject_id)
        )
    else:
        stmt = (
            stmt.join(Listing, Listing.id == PricePoint.listing_id)
            .join(Source, Source.id == Listing.source_id)
            .where(Listing.id == subject_id)
        )
    rows = (await session.execute(stmt.order_by(PricePoint.observed_at, PricePoint.id))).all()
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        [
            "observed_at",
            "source",
            "offer_id",
            "listing_id",
            "price",
            "currency",
            "price_eur",
            "shipping_eur",
            "in_stock",
            "area_m2",
        ]
    )
    for point, source_name in rows:
        # Prevent source names from becoming spreadsheet formulas.
        safe_name = (
            "'" + source_name
            if source_name.lstrip().startswith(("=", "+", "-", "@"))
            else source_name
        )
        writer.writerow(
            [
                point.observed_at.isoformat(),
                safe_name,
                point.offer_id,
                point.listing_id,
                point.price,
                point.currency,
                point.price_eur,
                point.shipping_eur,
                point.in_stock,
                point.area_m2,
            ]
        )
    return Response(
        output.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{kind}-{subject_id}-history.csv"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/products/{product_id}/history.csv")
async def export_product_history(session: Session, product_id: int):
    return await _history_csv(session, product_id, "product")


@router.get("/listings/{listing_id}/history.csv")
async def export_listing_history(session: Session, listing_id: int):
    return await _history_csv(session, listing_id, "listing")
