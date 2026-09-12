"""Ingest pipeline: RawItem -> database, with price history and change events.

Adapters produce items; this module owns everything else. It is deliberately the
only place that writes offers, listings and price points, so the rules about
when history is recorded live in exactly one spot.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from pricewatch.core.currency import to_eur
from pricewatch.core.enums import Condition, ListingKind, ListingStatus, SourceKind
from pricewatch.core.models import Listing, Offer, PricePoint, Source, utcnow
from pricewatch.core.schemas import RawItem
from pricewatch.core.text import normalize

# A history row is written when something changed, or when this much time has
# passed since the last observation, so charts keep a spine during flat periods.
HEARTBEAT = timedelta(hours=24)


@dataclass
class ChangeEvent:
    """Something the watch engine may care about."""

    kind: str  # new_offer | new_listing | price_change | restock | out_of_stock | removed
    offer_id: int | None = None
    listing_id: int | None = None
    source_id: int | None = None
    old_price_eur: float | None = None
    new_price_eur: float | None = None
    title: str = ""
    url: str = ""
    occurred_at: datetime = field(default_factory=utcnow)

    @property
    def drop_pct(self) -> float | None:
        if not self.old_price_eur or not self.new_price_eur or self.old_price_eur <= 0:
            return None
        return round((self.old_price_eur - self.new_price_eur) / self.old_price_eur * 100, 2)

    @property
    def is_drop(self) -> bool:
        pct = self.drop_pct
        return pct is not None and pct > 0


@dataclass
class IngestStats:
    found: int = 0
    new: int = 0
    changed: int = 0
    events: list[ChangeEvent] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def merge(self, other: IngestStats) -> None:
        self.found += other.found
        self.new += other.new
        self.changed += other.changed
        self.events.extend(other.events)
        self.errors.extend(other.errors)


def _should_record(
    last: PricePoint | None,
    price_eur: float | None,
    in_stock: bool,
    now: datetime,
    shipping_eur: float | None = None,
) -> bool:
    if last is None:
        return True
    if (
        last.price_eur != price_eur
        or last.shipping_eur != shipping_eur
        or last.in_stock != in_stock
    ):
        return True
    observed = last.observed_at
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=UTC)
    return now - observed >= HEARTBEAT


async def _last_price_point(
    session: AsyncSession, *, offer_id: int | None = None, listing_id: int | None = None
) -> PricePoint | None:
    stmt = sa.select(PricePoint).order_by(PricePoint.observed_at.desc()).limit(1)
    stmt = stmt.where(
        PricePoint.offer_id == offer_id if offer_id else PricePoint.listing_id == listing_id
    )
    return (await session.execute(stmt)).scalar_one_or_none()


# --------------------------------------------------------------------------
# Offers
# --------------------------------------------------------------------------
async def ingest_offer(session: AsyncSession, source: Source, item: RawItem) -> IngestStats:
    stats = IngestStats(found=1)
    now = utcnow()
    price_eur = float(to_eur(item.price, item.currency)) if item.price is not None else None
    shipping_eur = (
        float(to_eur(item.shipping, item.currency)) if item.shipping is not None else None
    )
    condition = item.condition.value
    if condition == Condition.UNKNOWN.value and source.kind in (
        SourceKind.RETAILER.value,
        SourceKind.AGGREGATOR.value,
    ):
        # Storefront catalogues generally omit condition because their normal
        # inventory is new. Preserve explicit used/refurbished values, but do
        # not replace the Offer model's meaningful default with "unknown".
        condition = Condition.NEW.value

    offer = (
        await session.execute(
            sa.select(Offer).where(
                Offer.source_id == source.id, Offer.external_id == item.external_id
            )
        )
    ).scalar_one_or_none()

    if offer is None:
        offer = Offer(
            source_id=source.id,
            external_id=item.external_id,
            url=item.url,
            title=item.title,
            normalized_title=normalize(item.title),
            image_url=item.image_url,
            seller=item.seller,
            condition=condition,
            current_price=item.price,
            currency=item.currency,
            current_price_eur=price_eur,
            shipping_eur=shipping_eur,
            in_stock=item.in_stock,
            first_seen_at=now,
            last_seen_at=now,
            raw=item.raw,
        )
        session.add(offer)
        await session.flush()
        stats.new = 1
        stats.events.append(
            ChangeEvent(
                kind="new_offer",
                offer_id=offer.id,
                source_id=source.id,
                new_price_eur=(price_eur + (shipping_eur or 0)) if price_eur is not None else None,
                title=offer.title,
                url=offer.url,
            )
        )
    else:
        old_price_eur = offer.current_price_eur
        old_shipping_eur = offer.shipping_eur
        was_in_stock = offer.in_stock

        offer.url = item.url or offer.url
        offer.title = item.title or offer.title
        offer.normalized_title = normalize(offer.title)
        offer.image_url = item.image_url or offer.image_url
        offer.seller = item.seller or offer.seller
        if condition != Condition.UNKNOWN.value:
            offer.condition = condition
        offer.last_seen_at = now
        offer.is_active = True
        if item.raw:
            offer.raw = {**(offer.raw or {}), **item.raw}

        new_shipping_eur = shipping_eur if item.shipping is not None else old_shipping_eur
        base_changed = price_eur is not None and old_price_eur != price_eur
        shipping_changed = item.shipping is not None and old_shipping_eur != new_shipping_eur
        old_landed = (
            old_price_eur + (old_shipping_eur or 0) if old_price_eur is not None else None
        )
        new_landed = (
            price_eur + (new_shipping_eur or 0) if price_eur is not None else old_landed
        )

        if base_changed:
            offer.current_price = item.price
            offer.currency = item.currency
            offer.current_price_eur = price_eur
        if item.shipping is not None:
            offer.shipping_eur = new_shipping_eur
        if base_changed or shipping_changed:
            offer.last_price_change_at = now
            stats.changed = 1
        if old_landed != new_landed:
            stats.events.append(
                ChangeEvent(
                    kind="price_change",
                    offer_id=offer.id,
                    source_id=source.id,
                    old_price_eur=old_landed,
                    new_price_eur=new_landed,
                    title=offer.title,
                    url=offer.url,
                )
            )

        if item.in_stock != was_in_stock:
            offer.in_stock = item.in_stock
            stats.changed = 1
            stats.events.append(
                ChangeEvent(
                    kind="restock" if item.in_stock else "out_of_stock",
                    offer_id=offer.id,
                    source_id=source.id,
                    new_price_eur=price_eur,
                    title=offer.title,
                    url=offer.url,
                )
            )

    last = await _last_price_point(session, offer_id=offer.id)
    effective_shipping = offer.shipping_eur
    observed_price_eur = offer.current_price_eur
    if _should_record(last, observed_price_eur, item.in_stock, now, effective_shipping):
        session.add(
            PricePoint(
                offer_id=offer.id,
                observed_at=now,
                price=offer.current_price,
                currency=offer.currency,
                price_eur=observed_price_eur,
                shipping_eur=effective_shipping,
                in_stock=item.in_stock,
            )
        )
    return stats


# --------------------------------------------------------------------------
# Listings
# --------------------------------------------------------------------------
def _apply_listing_fields(listing: Listing, item: RawItem, price_eur: float | None) -> None:
    listing.url = item.url or listing.url
    listing.title = item.title or listing.title
    listing.normalized_title = normalize(listing.title)
    listing.description = item.description or listing.description
    listing.seller = item.seller or listing.seller
    listing.location = item.location or listing.location
    listing.city = item.city or listing.city
    listing.district = item.district or listing.district
    listing.lat = item.lat if item.lat is not None else listing.lat
    listing.lon = item.lon if item.lon is not None else listing.lon
    listing.property_type = item.property_type or listing.property_type
    listing.area_m2 = item.area_m2 if item.area_m2 is not None else listing.area_m2
    listing.rooms = item.rooms if item.rooms is not None else listing.rooms
    listing.floor = item.floor if item.floor is not None else listing.floor
    listing.total_floors = (
        item.total_floors if item.total_floors is not None else listing.total_floors
    )
    listing.year_built = item.year_built if item.year_built is not None else listing.year_built
    if item.images:
        listing.images = item.images
    elif item.image_url and not listing.images:
        listing.images = [item.image_url]
    if item.attrs:
        listing.attrs = {**(listing.attrs or {}), **item.attrs}
    from pricewatch.adapters._bg_realestate import canonical_property_type, utility_availability

    if canonical_property_type(listing.property_type or listing.title) == "plot":
        utilities = utility_availability(listing.title, listing.description, listing.attrs)
        known = {f"has_{name}": value for name, value in utilities.items() if value is not None}
        if known:
            listing.attrs = {**(listing.attrs or {}), **known}
    if item.condition and item.condition.value != "unknown":
        listing.condition = item.condition.value
    listing.price_per_m2_eur = (
        round(price_eur / listing.area_m2, 2)
        if price_eur and listing.area_m2 and listing.area_m2 > 0
        else listing.price_per_m2_eur
    )


async def ingest_listing(
    session: AsyncSession, source: Source, item: RawItem, kind: ListingKind
) -> IngestStats:
    stats = IngestStats(found=1)
    now = utcnow()
    price_eur = float(to_eur(item.price, item.currency)) if item.price is not None else None

    listing = (
        await session.execute(
            sa.select(Listing).where(
                Listing.source_id == source.id, Listing.external_id == item.external_id
            )
        )
    ).scalar_one_or_none()

    if listing is None:
        listing = Listing(
            source_id=source.id,
            kind=kind.value,
            external_id=item.external_id,
            url=item.url,
            title=item.title,
            price=item.price,
            currency=item.currency,
            price_eur=price_eur,
            posted_at=item.posted_at,
            first_seen_at=now,
            last_seen_at=now,
            status=ListingStatus.ACTIVE.value,
            raw=item.raw,
        )
        _apply_listing_fields(listing, item, price_eur)
        session.add(listing)
        await session.flush()
        stats.new = 1
        stats.events.append(
            ChangeEvent(
                kind="new_listing",
                listing_id=listing.id,
                source_id=source.id,
                new_price_eur=price_eur,
                title=listing.title,
                url=listing.url,
            )
        )
    else:
        old_price_eur = listing.price_eur
        _apply_listing_fields(listing, item, price_eur)
        listing.last_seen_at = now
        listing.status = ListingStatus.ACTIVE.value

        if price_eur is not None and old_price_eur != price_eur:
            listing.price = item.price
            listing.currency = item.currency
            listing.price_eur = price_eur
            listing.last_price_change_at = now
            stats.changed = 1
            stats.events.append(
                ChangeEvent(
                    kind="price_change",
                    listing_id=listing.id,
                    source_id=source.id,
                    old_price_eur=old_price_eur,
                    new_price_eur=price_eur,
                    title=listing.title,
                    url=listing.url,
                )
            )

    last = await _last_price_point(session, listing_id=listing.id)
    if _should_record(last, price_eur, True, now):
        session.add(
            PricePoint(
                listing_id=listing.id,
                observed_at=now,
                price=item.price,
                currency=item.currency,
                price_eur=price_eur,
                in_stock=True,
            )
        )
    return stats


# --------------------------------------------------------------------------
# Batch entry point
# --------------------------------------------------------------------------
async def ingest(
    session: AsyncSession,
    source: Source,
    items: list[RawItem],
    kind: ListingKind | None = None,
) -> IngestStats:
    """Persist a batch. `kind` set means listings, None means offers."""
    stats = IngestStats()
    for item in items:
        try:
            if kind is not None:
                stats.merge(await ingest_listing(session, source, item, kind))
            else:
                stats.merge(await ingest_offer(session, source, item))
        except Exception as exc:
            logger.exception("Ingest failed for {} item {}", source.slug, item.external_id)
            stats.errors.append(f"{item.external_id}: {exc}")
    await session.flush()
    return stats


async def mark_stale_offers(session: AsyncSession, source: Source, days: int = 14) -> int:
    """Offers not seen for `days` are presumed delisted."""
    cutoff = utcnow() - timedelta(days=days)
    result = await session.execute(
        sa.update(Offer)
        .where(Offer.source_id == source.id, Offer.last_seen_at < cutoff, Offer.is_active.is_(True))
        .values(is_active=False, in_stock=False)
    )
    return result.rowcount or 0


async def mark_stale_listings(session: AsyncSession, source: Source, days: int = 7) -> int:
    """Classifieds disappear when sold; after `days` unseen, mark them removed."""
    cutoff = utcnow() - timedelta(days=days)
    result = await session.execute(
        sa.update(Listing)
        .where(
            Listing.source_id == source.id,
            Listing.last_seen_at < cutoff,
            Listing.status == ListingStatus.ACTIVE.value,
        )
        .values(status=ListingStatus.REMOVED.value)
    )
    return result.rowcount or 0


async def price_summary(session: AsyncSession, offer_ids: list[int]) -> dict[str, Any]:
    if not offer_ids:
        return {"min": None, "max": None, "avg": None}
    landed = PricePoint.price_eur + sa.func.coalesce(PricePoint.shipping_eur, 0)
    row = (
        await session.execute(
            sa.select(
                sa.func.min(landed),
                sa.func.max(landed),
                sa.func.avg(landed),
            ).where(
                PricePoint.offer_id.in_(offer_ids),
                PricePoint.price_eur.is_not(None),
                PricePoint.in_stock.is_(True),
            )
        )
    ).one()
    return {"min": row[0], "max": row[1], "avg": round(row[2], 2) if row[2] else None}
