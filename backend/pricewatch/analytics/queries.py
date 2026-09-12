"""Analytics: price history series, market trends and deal scoring."""

from __future__ import annotations

import statistics
from datetime import timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from pricewatch.core.enums import ListingKind, ListingStatus
from pricewatch.core.models import Listing, Offer, PricePoint, Product, Source, utcnow

RANGE_DAYS = {"1w": 7, "1m": 30, "3m": 90, "6m": 180, "1y": 365, "all": None}


def _cutoff(range_key: str):
    days = RANGE_DAYS.get(range_key, 90)
    return utcnow() - timedelta(days=days) if days else None


# --------------------------------------------------------------------------
# Per-product history
# --------------------------------------------------------------------------
async def product_history(
    session: AsyncSession, product_id: int, range_key: str = "3m"
) -> dict[str, Any]:
    """One series per source, plus the running best price across all sources."""
    offers = list(
        (
            await session.execute(
                sa.select(Offer.id, Offer.source_id, Source.name, Source.slug)
                .join(Source, Source.id == Offer.source_id)
                .where(Offer.product_id == product_id)
            )
        ).all()
    )
    if not offers:
        return {"series": [], "best": [], "stats": {}}

    offer_ids = [row.id for row in offers]
    stmt = sa.select(
        PricePoint.offer_id,
        PricePoint.observed_at,
        PricePoint.price_eur,
        PricePoint.shipping_eur,
        PricePoint.in_stock,
    ).where(PricePoint.offer_id.in_(offer_ids), PricePoint.price_eur.is_not(None))
    if (cutoff := _cutoff(range_key)) is not None:
        stmt = stmt.where(PricePoint.observed_at >= cutoff)
    rows = list((await session.execute(stmt.order_by(PricePoint.observed_at))).all())

    by_offer: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        by_offer.setdefault(row.offer_id, []).append(
            {
                "t": row.observed_at.isoformat(),
                "price": row.price_eur + (row.shipping_eur or 0),
                "in_stock": row.in_stock,
            }
        )

    series = [
        {
            "offer_id": row.id,
            "source_id": row.source_id,
            "source": row.name,
            "slug": row.slug,
            "points": by_offer.get(row.id, []),
        }
        for row in offers
        if by_offer.get(row.id)
    ]

    # Best-price envelope: for each observation time, the cheapest source then.
    envelope: list[dict[str, Any]] = []
    latest: dict[int, float] = {}
    for row in sorted(rows, key=lambda r: r.observed_at):
        if row.in_stock:
            latest[row.offer_id] = row.price_eur + (row.shipping_eur or 0)
        else:
            latest.pop(row.offer_id, None)
        if latest:
            envelope.append(
                {"t": row.observed_at.isoformat(), "price": round(min(latest.values()), 2)}
            )

    prices = [row.price_eur + (row.shipping_eur or 0) for row in rows if row.in_stock]
    stats = {
        "min": min(prices) if prices else None,
        "max": max(prices) if prices else None,
        "avg": round(statistics.fmean(prices), 2) if prices else None,
        "median": round(statistics.median(prices), 2) if prices else None,
        "points": len(prices),
    }
    return {"series": series, "best": _thin(envelope), "stats": stats}


async def listing_history(session: AsyncSession, listing_id: int) -> list[dict[str, Any]]:
    rows = list(
        (
            await session.execute(
                sa.select(PricePoint.observed_at, PricePoint.price_eur)
                .where(PricePoint.listing_id == listing_id, PricePoint.price_eur.is_not(None))
                .order_by(PricePoint.observed_at)
            )
        ).all()
    )
    return [{"t": r.observed_at.isoformat(), "price": r.price_eur} for r in rows]


def _thin(points: list[dict[str, Any]], limit: int = 600) -> list[dict[str, Any]]:
    """Downsample so a year of history stays a small JSON payload."""
    if len(points) <= limit:
        return points
    step = len(points) / limit
    return [points[int(i * step)] for i in range(limit)] + [points[-1]]


# --------------------------------------------------------------------------
# Market trends
# --------------------------------------------------------------------------
def _bucket_expr(column, granularity: str):
    fmt = {"day": "%Y-%m-%d", "week": "%Y-%W", "month": "%Y-%m"}.get(granularity, "%Y-%m-%d")
    dialect = sa.func.strftime(fmt, column)
    return dialect


async def real_estate_trend(
    session: AsyncSession,
    *,
    city: str | None = None,
    district: str | None = None,
    property_type: str | None = None,
    rooms: int | None = None,
    range_key: str = "1y",
    granularity: str = "month",
) -> dict[str, Any]:
    """Median price and €/m² over time for a market segment."""
    stmt = sa.select(
        Listing.first_seen_at, Listing.price_eur, Listing.price_per_m2_eur, Listing.area_m2
    ).where(
        Listing.kind == ListingKind.REAL_ESTATE.value,
        Listing.price_eur.is_not(None),
        Listing.duplicate_of_id.is_(None),
    )
    if city:
        stmt = stmt.where(Listing.city == city)
    if district:
        stmt = stmt.where(Listing.district == district)
    if property_type:
        stmt = stmt.where(Listing.property_type == property_type)
    if rooms:
        stmt = stmt.where(Listing.rooms == rooms)
    if (cutoff := _cutoff(range_key)) is not None:
        stmt = stmt.where(Listing.first_seen_at >= cutoff)

    rows = list((await session.execute(stmt)).all())
    buckets: dict[str, list[tuple[float, float | None]]] = {}
    for row in rows:
        key = _format_bucket(row.first_seen_at, granularity)
        buckets.setdefault(key, []).append((row.price_eur, row.price_per_m2_eur))

    points = []
    for key in sorted(buckets):
        prices = [p for p, _ in buckets[key]]
        ppm = [m for _, m in buckets[key] if m]
        points.append(
            {
                "t": key,
                "median_price": round(statistics.median(prices), 2),
                "avg_price": round(statistics.fmean(prices), 2),
                "median_price_per_m2": round(statistics.median(ppm), 2) if ppm else None,
                "count": len(prices),
            }
        )
    return {"points": points, "total": len(rows)}


def _format_bucket(dt, granularity: str) -> str:
    if granularity == "month":
        return dt.strftime("%Y-%m")
    if granularity == "week":
        return dt.strftime("%Y-W%V")
    return dt.strftime("%Y-%m-%d")


async def district_summary(
    session: AsyncSession, city: str | None = None, min_count: int = 3
) -> list[dict[str, Any]]:
    """Median €/m² per district - the real-estate page's comparison table."""
    stmt = sa.select(Listing.district, Listing.price_per_m2_eur, Listing.price_eur).where(
        Listing.kind == ListingKind.REAL_ESTATE.value,
        Listing.status == ListingStatus.ACTIVE.value,
        Listing.district.is_not(None),
        Listing.price_per_m2_eur.is_not(None),
        Listing.duplicate_of_id.is_(None),
    )
    if city:
        stmt = stmt.where(Listing.city == city)

    grouped: dict[str, list[tuple[float, float]]] = {}
    for row in (await session.execute(stmt)).all():
        grouped.setdefault(row.district, []).append((row.price_per_m2_eur, row.price_eur or 0))

    out = []
    for district, values in grouped.items():
        if len(values) < min_count:
            continue
        ppm = [v[0] for v in values]
        out.append(
            {
                "district": district,
                "median_price_per_m2": round(statistics.median(ppm), 2),
                "min_price_per_m2": round(min(ppm), 2),
                "max_price_per_m2": round(max(ppm), 2),
                "count": len(values),
            }
        )
    return sorted(out, key=lambda d: -d["median_price_per_m2"])


async def category_trend(
    session: AsyncSession, category: str | None = None, range_key: str = "1y"
) -> dict[str, Any]:
    """Median offer price over time for a product category."""
    stmt = (
        sa.select(PricePoint.observed_at, PricePoint.price_eur, PricePoint.shipping_eur)
        .join(Offer, Offer.id == PricePoint.offer_id)
        .where(PricePoint.price_eur.is_not(None), PricePoint.in_stock.is_(True))
    )
    if category:
        stmt = stmt.join(Product, Product.id == Offer.product_id).where(
            Product.category == category
        )
    if (cutoff := _cutoff(range_key)) is not None:
        stmt = stmt.where(PricePoint.observed_at >= cutoff)

    buckets: dict[str, list[float]] = {}
    for row in (await session.execute(stmt)).all():
        buckets.setdefault(_format_bucket(row.observed_at, "month"), []).append(
            row.price_eur + (row.shipping_eur or 0)
        )
    return {
        "points": [
            {
                "t": key,
                "median_price": round(statistics.median(buckets[key]), 2),
                "count": len(buckets[key]),
            }
            for key in sorted(buckets)
        ]
    }


# --------------------------------------------------------------------------
# Deal scoring
# --------------------------------------------------------------------------
async def score_listing_deal(session: AsyncSession, listing: Listing) -> dict[str, Any] | None:
    """How far below comparable listings this one is priced.

    Comparables are same-kind listings from the last 90 days, matched on
    district+rooms for property and on title similarity for goods.
    """
    if not listing.price_eur:
        return None
    cutoff = utcnow() - timedelta(days=90)

    if listing.kind == ListingKind.REAL_ESTATE.value:
        if not listing.price_per_m2_eur:
            return None
        stmt = sa.select(Listing.price_per_m2_eur).where(
            Listing.kind == ListingKind.REAL_ESTATE.value,
            Listing.id != listing.id,
            Listing.price_per_m2_eur.is_not(None),
            Listing.first_seen_at >= cutoff,
            Listing.duplicate_of_id.is_(None),
        )
        if listing.district:
            stmt = stmt.where(Listing.district == listing.district)
        elif listing.city:
            stmt = stmt.where(Listing.city == listing.city)
        if listing.rooms:
            stmt = stmt.where(Listing.rooms == listing.rooms)
        values = [v for (v,) in (await session.execute(stmt)).all() if v]
        subject = listing.price_per_m2_eur
        metric = "price_per_m2"
    else:
        from pricewatch.core.text import tokens

        words = [w for w in tokens(listing.title) if len(w) > 3][:3]
        if not words:
            return None
        stmt = sa.select(Listing.price_eur).where(
            Listing.kind == ListingKind.SECONDHAND.value,
            Listing.id != listing.id,
            Listing.price_eur.is_not(None),
            Listing.first_seen_at >= cutoff,
            Listing.duplicate_of_id.is_(None),
            sa.and_(*[Listing.normalized_title.contains(w) for w in words]),
        )
        values = [v for (v,) in (await session.execute(stmt)).all() if v]
        subject = listing.price_eur
        metric = "price"

    if len(values) < 5:
        return None  # too thin a sample to call anything a deal
    median = statistics.median(values)
    if median <= 0:
        return None
    discount = round((median - subject) / median * 100, 1)
    return {
        "metric": metric,
        "median": round(median, 2),
        "value": round(subject, 2),
        "discount_pct": discount,
        "sample": len(values),
        "is_deal": discount >= 15,
    }


async def best_deals(session: AsyncSession, hours: int = 24, limit: int = 5) -> list[dict[str, Any]]:
    """Recently-seen goods and listings priced well under comparables.

    Goods need a real history sample (or several competing offers) before we
    call them a deal; this avoids presenting arbitrary low-priced accessories as
    bargains simply because their absolute price is small.
    """
    since = utcnow() - timedelta(hours=hours)
    listings = list(
        (
            await session.execute(
                sa.select(Listing)
                .where(
                    Listing.first_seen_at >= since,
                    Listing.price_eur.is_not(None),
                    Listing.status == ListingStatus.ACTIVE.value,
                    Listing.duplicate_of_id.is_(None),
                )
                .limit(300)
            )
        ).scalars()
    )
    scored = []
    for listing in listings:
        score = await score_listing_deal(session, listing)
        if score and score["is_deal"]:
            scored.append(
                {
                    "kind": "listing",
                    "listing_id": listing.id,
                    "title": listing.title,
                    "url": listing.url,
                    "price_eur": listing.price_eur,
                    "discount_pct": score["discount_pct"],
                    "median": score["median"],
                    "metric": score["metric"],
                }
            )
    offers = list((await session.execute(
        sa.select(Offer).where(Offer.is_active.is_(True), Offer.current_price_eur.is_not(None))
    )).scalars())
    for offer in offers:
        points = [price + (shipping or 0) for price, shipping in (await session.execute(
            sa.select(PricePoint.price_eur, PricePoint.shipping_eur).where(
                PricePoint.offer_id == offer.id, PricePoint.price_eur.is_not(None),
                PricePoint.in_stock.is_(True),
                PricePoint.observed_at >= utcnow() - timedelta(days=180),
            ).order_by(PricePoint.observed_at)
        )).all()]
        if len(points) < 3:
            continue
        median = statistics.median(points)
        landed = offer.current_price_eur + (offer.shipping_eur or 0)
        discount = round((median - landed) / median * 100, 1) if median else 0
        if discount >= 15:
            source = await session.get(Source, offer.source_id)
            scored.append({
                "kind": "offer", "offer_id": offer.id, "product_id": offer.product_id,
                "title": offer.title, "url": offer.url, "price_eur": landed,
                "discount_pct": discount, "median": round(median, 2), "metric": "price",
                "source_name": source.name if source else None,
            })
    return sorted(scored, key=lambda d: -d["discount_pct"])[:limit]


async def overview(session: AsyncSession) -> dict[str, Any]:
    """Counters for the dashboard header."""
    async def count(model, *where):
        stmt = sa.select(sa.func.count()).select_from(model)
        if where:
            stmt = stmt.where(*where)
        return (await session.execute(stmt)).scalar_one()

    day_ago = utcnow() - timedelta(hours=24)
    return {
        "products": await count(Product),
        "offers": await count(Offer, Offer.is_active.is_(True)),
        "listings": await count(Listing, Listing.status == ListingStatus.ACTIVE.value),
        "real_estate": await count(
            Listing,
            Listing.kind == ListingKind.REAL_ESTATE.value,
            Listing.status == ListingStatus.ACTIVE.value,
        ),
        "price_points": await count(PricePoint),
        "new_last_24h": await count(Listing, Listing.first_seen_at >= day_ago),
        "sources_enabled": await count(Source, Source.enabled.is_(True)),
        "sources_attention": await count(Source, Source.needs_attention.is_(True)),
    }
