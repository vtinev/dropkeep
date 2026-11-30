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
        PricePoint.landed_eur.label("landed"),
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
                "price": row.landed,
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
    for row in rows:
        if row.in_stock:
            latest[row.offer_id] = row.landed
        else:
            latest.pop(row.offer_id, None)
        if latest:
            envelope.append(
                {"t": row.observed_at.isoformat(), "price": round(min(latest.values()), 2)}
            )

    prices = [row.landed for row in rows if row.in_stock]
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


def _market_listing():
    """Asking-price listings only: court auctions start below market by design."""
    return Listing.attrs["auction"].as_boolean().is_not(True)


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
    """Observed prices, with each listing counted once per time bucket.

    Segment filters use current listing attributes. Historical €/m² is available
    only where the observation includes an area snapshot; never invent old areas.
    """
    stmt = (
        sa.select(Listing.id, PricePoint.observed_at, PricePoint.price_eur, PricePoint.area_m2)
        .join(PricePoint, PricePoint.listing_id == Listing.id)
        .where(
            Listing.kind == ListingKind.REAL_ESTATE.value,
            PricePoint.price_eur.is_not(None),
            Listing.duplicate_of_id.is_(None),
            _market_listing(),
        )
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
        stmt = stmt.where(PricePoint.observed_at >= cutoff)

    rows = list((await session.execute(stmt.order_by(PricePoint.observed_at, PricePoint.id))).all())
    buckets: dict[str, dict[int, tuple[float, float | None]]] = {}
    for row in rows:
        key = _format_bucket(row.observed_at, granularity)
        ppm = row.price_eur / row.area_m2 if row.area_m2 and row.area_m2 > 0 else None
        buckets.setdefault(key, {})[row.id] = (row.price_eur, ppm)

    points = []
    for key in sorted(buckets):
        prices = [p for p, _ in buckets[key].values()]
        ppm = [m for _, m in buckets[key].values() if m is not None]
        points.append(
            {
                "t": key,
                "median_price": round(statistics.median(prices), 2),
                "avg_price": round(statistics.fmean(prices), 2),
                "median_price_per_m2": round(statistics.median(ppm), 2) if ppm else None,
                "count": len(prices),
            }
        )
    return {"points": points, "total": len({row.id for row in rows}), "basis": "observed_prices"}


def _format_bucket(dt, granularity: str) -> str:
    if granularity == "month":
        return dt.strftime("%Y-%m")
    if granularity == "week":
        return dt.strftime("%G-W%V")
    return dt.strftime("%Y-%m-%d")


async def district_summary(
    session: AsyncSession, city: str | None = None, min_count: int = 3
) -> list[dict[str, Any]]:
    """Median €/m² per district - the real-estate page's comparison table."""
    stmt = sa.select(Listing.district, Listing.price_per_m2_eur).where(
        Listing.kind == ListingKind.REAL_ESTATE.value,
        Listing.status == ListingStatus.ACTIVE.value,
        Listing.district.is_not(None),
        Listing.price_per_m2_eur.is_not(None),
        Listing.duplicate_of_id.is_(None),
        _market_listing(),
    )
    if city:
        stmt = stmt.where(Listing.city == city)

    grouped: dict[str, list[float]] = {}
    for row in (await session.execute(stmt)).all():
        grouped.setdefault(row.district, []).append(row.price_per_m2_eur)

    out = []
    for district, ppm in grouped.items():
        if len(ppm) < min_count:
            continue
        out.append(
            {
                "district": district,
                "median_price_per_m2": round(statistics.median(ppm), 2),
                "min_price_per_m2": round(min(ppm), 2),
                "max_price_per_m2": round(max(ppm), 2),
                "count": len(ppm),
            }
        )
    return sorted(out, key=lambda d: -d["median_price_per_m2"])


# --------------------------------------------------------------------------
# Deal scoring
# --------------------------------------------------------------------------
async def score_listing_deal(
    session: AsyncSession, listing: Listing, comparables: dict[tuple, list] | None = None
) -> dict[str, Any] | None:
    """How far below comparable listings this one is priced.

    Comparables are same-kind listings from the last 90 days, matched on
    district+rooms for property and on title similarity for goods. Pass a
    `comparables` dict to share them between calls: many listings in one batch
    have the same city, type, district and rooms.
    """
    if not listing.price_eur:
        return None
    cutoff = utcnow() - timedelta(days=90)

    if listing.kind == ListingKind.REAL_ESTATE.value:
        if not listing.price_per_m2_eur or not listing.city or not listing.property_type:
            return None
        key: tuple = ("re", listing.city, listing.property_type, listing.district, listing.rooms)
        stmt = sa.select(Listing.id, Listing.price_per_m2_eur).where(
            Listing.kind == ListingKind.REAL_ESTATE.value,
            Listing.price_per_m2_eur.is_not(None),
            Listing.first_seen_at >= cutoff,
            Listing.duplicate_of_id.is_(None),
            Listing.status == ListingStatus.ACTIVE.value,
            Listing.city == listing.city,
            Listing.property_type == listing.property_type,
            _market_listing(),
        )
        if listing.district:
            stmt = stmt.where(Listing.district == listing.district)
        if listing.rooms:
            stmt = stmt.where(Listing.rooms == listing.rooms)
        subject = listing.price_per_m2_eur
        metric = "price_per_m2"
    else:
        from pricewatch.core.text import tokens

        words = [w for w in tokens(listing.title) if len(w) > 3][:3]
        if not words:
            return None
        key = ("goods", *words)
        stmt = sa.select(Listing.id, Listing.price_eur).where(
            Listing.kind == ListingKind.SECONDHAND.value,
            Listing.price_eur.is_not(None),
            Listing.first_seen_at >= cutoff,
            Listing.duplicate_of_id.is_(None),
            sa.and_(*[Listing.normalized_title.contains(w) for w in words]),
        )
        subject = listing.price_eur
        metric = "price"

    if comparables is None:
        comparables = {}
    if key not in comparables:
        comparables[key] = (await session.execute(stmt)).all()
    values = [v for listing_id, v in comparables[key] if v and listing_id != listing.id]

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


# Far below every comparable is nearly always a bad comparison (a plot priced
# per m² against built houses, an accessory against the console), not a deal.
MAX_PLAUSIBLE_DISCOUNT = 75.0


async def _interests(session: AsyncSession) -> dict[str, Any]:
    """What the user has said they care about: enabled watches and the things
    on their shopping lists."""
    from pricewatch.core.enums import WatchType
    from pricewatch.core.models import ShoppingListItem, Watch

    watches = list(
        (
            await session.execute(
                sa.select(Watch).where(
                    Watch.enabled.is_(True), Watch.type != WatchType.PROMOTION.value
                )
            )
        ).scalars()
    )
    items = (await session.execute(sa.select(ShoppingListItem.kind, ShoppingListItem.ref_id))).all()
    refs: dict[str, set[int]] = {"offer": set(), "listing": set(), "product": set()}
    for kind, ref_id in items:
        if ref_id is not None and kind in refs:
            refs[kind].add(ref_id)
    return {
        "watches": watches,
        "product_ids": {w.product_id for w in watches if w.product_id} | refs["product"],
        "offer_ids": refs["offer"],
        "listing_ids": refs["listing"],
    }


def _listing_wanted(listing: Listing, interests: dict[str, Any]) -> bool:
    from pricewatch.watches.engine import watch_matches_listing

    if listing.id in interests["listing_ids"]:
        return True
    return any(
        w.type in ("search", "real_estate") and watch_matches_listing(w, listing)
        for w in interests["watches"]
    )


def _offer_wanted(offer: Offer, interests: dict[str, Any]) -> bool:
    from pricewatch.watches.engine import watch_matches_search_offer

    if offer.id in interests["offer_ids"] or offer.product_id in interests["product_ids"]:
        return True
    return any(watch_matches_search_offer(w, offer) for w in interests["watches"])


async def best_deals(
    session: AsyncSession,
    hours: int = 24,
    limit: int = 5,
    *,
    scope: str = "all",
    min_discount: float = 15.0,
) -> list[dict[str, Any]]:
    """Recently-seen goods and listings priced well under comparables.

    Goods need a real history sample (or several competing offers) before we
    call them a deal; this avoids presenting arbitrary low-priced accessories as
    bargains simply because their absolute price is small.

    `scope="interests"` keeps only deals that match an enabled watch or are on
    a shopping list.
    """
    interests = await _interests(session) if scope == "interests" else None
    min_discount = max(15.0, min_discount)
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
                .order_by(Listing.first_seen_at.desc())
                # The interest filter is cheap, so it can look at more of them.
                .limit(3000 if interests is not None else 300)
            )
        ).scalars()
    )
    scored = []
    comparables: dict[tuple, list] = {}
    for listing in listings:
        if interests is not None and not _listing_wanted(listing, interests):
            continue
        score = await score_listing_deal(session, listing, comparables)
        if (
            score
            and score["is_deal"]
            and min_discount <= score["discount_pct"] <= MAX_PLAUSIBLE_DISCOUNT
        ):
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
                    "sample": score["sample"],
                }
            )
    offers = [
        offer
        for offer in (
            await session.execute(
                sa.select(Offer).where(
                    Offer.is_active.is_(True), Offer.current_price_eur.is_not(None)
                )
            )
        ).scalars()
        if interests is None or _offer_wanted(offer, interests)
    ]
    # Six months of in-stock prices for every offer, a few queries in all.
    history: dict[int, list[float]] = {}
    ids = [offer.id for offer in offers]
    for start in range(0, len(ids), 500):  # SQLite caps the parameters per statement
        rows = await session.execute(
            sa.select(PricePoint.offer_id, PricePoint.landed_eur).where(
                PricePoint.offer_id.in_(ids[start : start + 500]),
                PricePoint.price_eur.is_not(None),
                PricePoint.in_stock.is_(True),
                PricePoint.observed_at >= utcnow() - timedelta(days=180),
            )
        )
        for offer_id, landed in rows:
            history.setdefault(offer_id, []).append(landed)
    source_names = dict((await session.execute(sa.select(Source.id, Source.name))).all())
    for offer in offers:
        points = history.get(offer.id, [])
        if len(points) < 3:
            continue
        median = statistics.median(points)
        landed = offer.landed_eur
        discount = round((median - landed) / median * 100, 1) if median else 0
        if min_discount <= discount <= MAX_PLAUSIBLE_DISCOUNT:
            scored.append(
                {
                    "kind": "offer",
                    "offer_id": offer.id,
                    "product_id": offer.product_id,
                    "title": offer.title,
                    "url": offer.url,
                    "price_eur": landed,
                    "discount_pct": discount,
                    "median": round(median, 2),
                    "metric": "price",
                    "source_name": source_names.get(offer.source_id),
                    "sample": len(points),
                }
            )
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
