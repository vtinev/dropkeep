"""Watch evaluation.

Change events produced by the ingest pipeline are matched against every enabled
watch here, and turned into rows in the notification outbox. Evaluation is
event-driven rather than polling: a crawl started for one watch can legitimately
satisfy another, so all events are offered to all watches.

Deduplication is by `Notification.dedup_key`, a unique column. That is what
makes alerts exactly-once even across restarts and overlapping crawls.
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from loguru import logger
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from pricewatch.config import settings
from pricewatch.core.enums import ListingStatus, NotificationStatus, NotifyOn, WatchType
from pricewatch.core.models import Listing, Notification, Offer, Product, Source, Watch, utcnow
from pricewatch.core.text import normalize, search_relevance
from pricewatch.scraping.pipeline import ChangeEvent

# A search watch's query must resemble the item this closely to alert. Set low
# enough to tolerate word order and Bulgarian/English mixing, high enough that
# a "thinkpad" watch does not fire on every laptop listing.
QUERY_MATCH_THRESHOLD = 0.62


def _num(criteria: dict[str, Any], key: str) -> float | None:
    value = criteria.get(key)
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _within(value: float | None, low: float | None, high: float | None) -> bool:
    """A missing value fails a bound that was explicitly set - an advert with no
    stated size should not satisfy "at least 80 m²"."""
    if low is not None and (value is None or value < low):
        return False
    return not (high is not None and (value is None or value > high))


def _text_contains(haystack: str | None, needle: str) -> bool:
    return bool(haystack) and normalize(needle) in normalize(haystack)


def _seller_excluded(seller: str | None, criteria: dict[str, Any]) -> bool:
    excluded = [value for value in (criteria.get("exclude_sellers") or []) if value]
    return any(_text_contains(seller, value) for value in excluded)


# --------------------------------------------------------------------------
# Matchers
# --------------------------------------------------------------------------
def _matches_ranges(listing: Listing, criteria: dict[str, Any]) -> bool:
    """Price, area, rooms and price-per-m² limits."""
    if not _within(
        listing.price_eur, _num(criteria, "min_price_eur"), _num(criteria, "max_price_eur")
    ):
        return False
    if not _within(listing.area_m2, _num(criteria, "min_area_m2"), _num(criteria, "max_area_m2")):
        return False
    rooms = float(listing.rooms) if listing.rooms is not None else None
    if not _within(rooms, _num(criteria, "min_rooms"), _num(criteria, "max_rooms")):
        return False
    max_ppm = _num(criteria, "max_price_per_m2_eur")
    return max_ppm is None or (
        listing.price_per_m2_eur is not None and listing.price_per_m2_eur <= max_ppm
    )


def _matches_location(listing: Listing, criteria: dict[str, Any]) -> bool:
    """Region (with optional settlement), or a city named in the listing's text."""
    if criteria.get("region"):
        from pricewatch.core.property_locations import matches_location

        return matches_location(listing, criteria["region"], criteria.get("city"))
    city = criteria.get("city")
    return not city or _text_contains(listing.city, city) or _text_contains(listing.location, city)


def _matches_districts(listing: Listing, criteria: dict[str, Any]) -> bool:
    """Any selected district named in the district, location or title."""
    districts = [d for d in (criteria.get("districts") or []) if d]
    if not districts:
        return True
    haystack = " ".join(filter(None, [listing.district, listing.location, listing.title]))
    return any(_text_contains(haystack, d) for d in districts)


def _matches_property_type(listing: Listing, criteria: dict[str, Any]) -> bool:
    """Any selected property type; older watches store a single one."""
    ptypes = [t for t in (criteria.get("property_types") or []) if t]
    if criteria.get("property_type") and criteria["property_type"] not in ptypes:
        ptypes.append(criteria["property_type"])
    return not ptypes or any(
        listing.property_type == ptype
        # Fall back to the raw Bulgarian string adapters put in attrs.
        or _text_contains((listing.attrs or {}).get("property_type_bg"), ptype)
        for ptype in ptypes
    )


def _matches_utilities(listing: Listing, criteria: dict[str, Any]) -> bool:
    """Water and electricity, when required, must be stated as available."""
    if not (criteria.get("has_water") or criteria.get("has_electricity")):
        return True
    from pricewatch.adapters._bg_realestate import utility_availability

    utilities = utility_availability(listing.title, listing.description, listing.attrs)
    if criteria.get("has_water") and utilities["water"] is not True:
        return False
    return not (criteria.get("has_electricity") and utilities["electricity"] is not True)


def _matches_condition_and_seller(listing: Listing, criteria: dict[str, Any]) -> bool:
    """Required condition, and no excluded seller."""
    condition = criteria.get("condition")
    if condition and listing.condition != condition:
        return False
    return not _seller_excluded(listing.seller, criteria)


def _has_no_excluded_words(listing: Listing, criteria: dict[str, Any]) -> bool:
    """None of the excluded words in the title or description."""
    exclude = [w for w in (criteria.get("exclude_words") or []) if w]
    if not exclude:
        return True
    blob = f"{listing.title} {listing.description or ''}"
    return not any(_text_contains(blob, word) for word in exclude)


# Checked in order; the first failing check stops the evaluation.
_LISTING_CHECKS = (
    _matches_ranges,
    _matches_location,
    _matches_districts,
    _matches_property_type,
    _matches_utilities,
    _matches_condition_and_seller,
    _has_no_excluded_words,
)


def listing_matches_criteria(listing: Listing, criteria: dict[str, Any]) -> bool:
    """Structured filters shared by search and real-estate watches."""
    return all(check(listing, criteria) for check in _LISTING_CHECKS)


def watch_matches_listing(watch: Watch, listing: Listing) -> bool:
    if watch.type == WatchType.PROMOTION.value:
        return False  # promotion watches only look at chain promotions
    if watch.source_ids and listing.source_id not in watch.source_ids:
        return False
    if listing.status != ListingStatus.ACTIVE.value:
        return False
    if listing.duplicate_of_id is not None:
        return False  # a repost of an ad already alerted on
    if not listing_matches_criteria(listing, watch.criteria or {}):
        return False

    if watch.type == WatchType.REAL_ESTATE.value:
        return True

    if watch.query:
        return search_relevance(watch.query, listing.title) >= QUERY_MATCH_THRESHOLD
    return True


def watch_matches_offer_event(watch: Watch, event: ChangeEvent, offer: Offer) -> bool:
    if watch.type != WatchType.PRODUCT.value:
        return False
    if watch.product_id is None or offer.product_id != watch.product_id:
        return False
    if watch.source_ids and offer.source_id not in watch.source_ids:
        return False

    if event.kind == "restock":
        return watch.notify_on in (NotifyOn.RESTOCK.value, NotifyOn.ANY_DROP.value)
    if event.kind != "price_change":
        return False
    if event.new_price_eur is None:
        return False

    if watch.notify_on == NotifyOn.BELOW_TARGET.value:
        return watch.target_price_eur is not None and event.new_price_eur <= watch.target_price_eur

    drop = event.drop_pct
    if drop is None or drop <= 0:
        return False
    threshold = watch.drop_threshold_pct or settings.default_drop_threshold_pct
    if drop < threshold:
        return False
    if watch.target_price_eur is not None and event.new_price_eur > watch.target_price_eur:
        return watch.notify_on == NotifyOn.ANY_DROP.value
    return True


def watch_matches_search_offer(watch: Watch, offer: Offer) -> bool:
    """Search watches cover retailer offers as well as classified listings."""
    if watch.type != WatchType.SEARCH.value or not watch.query:
        return False
    if watch.source_ids and offer.source_id not in watch.source_ids:
        return False
    criteria = watch.criteria or {}
    if _seller_excluded(offer.seller, criteria):
        return False
    if not _within(
        offer.landed_eur,
        _num(criteria, "min_price_eur"),
        _num(criteria, "max_price_eur"),
    ):
        return False
    if (condition := criteria.get("condition")) and offer.condition != condition:
        return False
    exclude = [word for word in (criteria.get("exclude_words") or []) if word]
    if any(_text_contains(offer.title, word) for word in exclude):
        return False
    return search_relevance(watch.query, offer.title) >= QUERY_MATCH_THRESHOLD


# --------------------------------------------------------------------------
# Evaluation
# --------------------------------------------------------------------------
async def _enabled_watches(session: AsyncSession, types: list[str] | None = None) -> list[Watch]:
    stmt = sa.select(Watch).where(Watch.enabled.is_(True))
    if types:
        stmt = stmt.where(Watch.type.in_(types))
    return list((await session.execute(stmt)).scalars())


async def _queue(
    session: AsyncSession, watch: Watch, event_name: str, dedup_key: str, payload: dict[str, Any]
) -> bool:
    """Insert an outbox row unless an identical one already exists."""
    payload = {
        **payload,
        "watch_name": watch.name,
        "reason": {
            "type": watch.type,
            "query": watch.query,
            "criteria": watch.criteria,
            "notify_on": watch.notify_on,
            "target_price_eur": watch.target_price_eur,
            "drop_threshold_pct": watch.drop_threshold_pct,
        },
    }
    existing = (
        await session.execute(sa.select(Notification.id).where(Notification.dedup_key == dedup_key))
    ).scalar_one_or_none()
    if existing:
        return False

    try:
        async with session.begin_nested():
            session.add(
                Notification(
                    watch_id=watch.id,
                    event=event_name,
                    dedup_key=dedup_key,
                    payload=payload,
                    status=NotificationStatus.PENDING.value,
                )
            )
            await session.flush()
    except IntegrityError:
        # Lost a race with a concurrent crawl; the other row is equivalent.
        return False
    watch.last_triggered_at = utcnow()
    return True


async def evaluate_events(session: AsyncSession, events: list[ChangeEvent]) -> int:
    """Turn pipeline events into queued notifications. Returns how many queued."""
    if not events:
        return 0

    watches = await _enabled_watches(session)
    active = [w for w in watches if not w.is_muted]
    if not active:
        return 0

    listing_ids = {e.listing_id for e in events if e.listing_id}
    offer_ids = {e.offer_id for e in events if e.offer_id}

    listings: dict[int, Listing] = {}
    if listing_ids:
        listings = {
            row.id: row
            for row in (
                await session.execute(sa.select(Listing).where(Listing.id.in_(listing_ids)))
            ).scalars()
        }
    offers: dict[int, Offer] = {}
    if offer_ids:
        offers = {
            row.id: row
            for row in (
                await session.execute(sa.select(Offer).where(Offer.id.in_(offer_ids)))
            ).scalars()
        }

    queued = 0
    for event in events:
        if event.listing_id and (listing := listings.get(event.listing_id)):
            queued += await _evaluate_listing_event(session, active, event, listing)
        elif event.offer_id and (offer := offers.get(event.offer_id)):
            queued += await _evaluate_offer_event(session, active, event, offer)
    return queued


async def _evaluate_listing_event(
    session: AsyncSession, watches: list[Watch], event: ChangeEvent, listing: Listing
) -> int:
    if event.kind not in ("new_listing", "price_change"):
        return 0
    if event.kind == "price_change" and not event.is_drop:
        return 0

    queued = 0
    for watch in watches:
        if watch.type not in (WatchType.SEARCH.value, WatchType.REAL_ESTATE.value):
            continue
        if not watch_matches_listing(watch, listing):
            continue
        if event.kind == "price_change":
            threshold = watch.drop_threshold_pct or settings.default_drop_threshold_pct
            if (event.drop_pct or 0) < threshold:
                continue
            key = f"w{watch.id}:l{listing.id}:drop:{event.new_price_eur}"
            name = "price_drop"
        else:
            key = f"w{watch.id}:l{listing.id}:new"
            name = "new_listing"
        if event.kind == "price_change":
            key += f":{event.occurred_at:%Y%m%d%H%M}"

        if await _queue(session, watch, name, key, _listing_payload(listing, event)):
            queued += 1
    return queued


async def _evaluate_offer_event(
    session: AsyncSession, watches: list[Watch], event: ChangeEvent, offer: Offer
) -> int:
    queued = 0
    product_title = None
    for watch in watches:
        is_search = watch_matches_search_offer(watch, offer)
        if is_search:
            if event.kind not in ("new_offer", "price_change", "restock"):
                continue
            if event.kind == "price_change" and not event.is_drop:
                continue
        elif not watch_matches_offer_event(watch, event, offer):
            continue
        if product_title is None and offer.product_id:
            product_title = (
                await session.execute(
                    sa.select(Product.title).where(Product.id == offer.product_id)
                )
            ).scalar_one_or_none()
        name = (
            "new_offer"
            if is_search and event.kind == "new_offer"
            else "restock"
            if event.kind == "restock"
            else "price_drop"
        )
        key = f"w{watch.id}:o{offer.id}:{name}"
        if name != "new_offer":
            key += f":{event.occurred_at:%Y%m%d%H%M}"
        payload = _offer_payload(offer, event, product_title)
        if await _queue(session, watch, name, key, payload):
            queued += 1
    return queued


def _listing_payload(listing: Listing, event: ChangeEvent) -> dict[str, Any]:
    return {
        "kind": "listing",
        "listing_id": listing.id,
        "source_id": listing.source_id,
        "title": listing.title,
        "url": listing.url,
        "price_eur": listing.price_eur,
        "price": listing.price,
        "currency": listing.currency,
        "old_price_eur": event.old_price_eur,
        "drop_pct": event.drop_pct,
        "image": (listing.images or [None])[0],
        "location": listing.location or listing.city,
        "area_m2": listing.area_m2,
        "rooms": listing.rooms,
        "price_per_m2_eur": listing.price_per_m2_eur,
        "condition": listing.condition,
        "auction": _auction_info(listing),
    }


def _auction_info(listing: Listing) -> dict[str, Any] | None:
    attrs = listing.attrs or {}
    if not attrs.get("auction"):
        return None
    keys = ("bidding_from", "bidding_to", "partial_share")
    return {key: attrs[key] for key in keys if attrs.get(key)}


def _offer_payload(offer: Offer, event: ChangeEvent, product_title: str | None) -> dict[str, Any]:
    return {
        "kind": "offer",
        "offer_id": offer.id,
        "product_id": offer.product_id,
        "source_id": offer.source_id,
        "title": product_title or offer.title,
        "offer_title": offer.title,
        "url": offer.url,
        "price_eur": event.new_price_eur,
        "price": offer.current_price,
        "currency": offer.currency,
        "old_price_eur": event.old_price_eur,
        "drop_pct": event.drop_pct,
        "image": offer.image_url,
        "in_stock": offer.in_stock,
        "event": event.kind,
    }


# --------------------------------------------------------------------------
# Dry run (used by the UI's "test watch" button)
# --------------------------------------------------------------------------
async def _dry_run_listings(session: AsyncSession, watch: Watch, limit: int) -> list[Listing]:
    stmt = sa.select(Listing).where(
        Listing.status == ListingStatus.ACTIVE.value, Listing.duplicate_of_id.is_(None)
    )
    if watch.source_ids:
        stmt = stmt.where(Listing.source_id.in_(watch.source_ids))
    if watch.type == WatchType.REAL_ESTATE.value:
        stmt = stmt.where(Listing.kind == "real_estate")

    criteria = watch.criteria or {}
    if (value := _num(criteria, "max_price_eur")) is not None:
        stmt = stmt.where(Listing.price_eur <= value)
    if (value := _num(criteria, "min_price_eur")) is not None:
        stmt = stmt.where(Listing.price_eur >= value)

    rows = list(
        (await session.execute(stmt.order_by(Listing.first_seen_at.desc()).limit(500))).scalars()
    )
    return [row for row in rows if watch_matches_listing(watch, row)][:limit]


async def dry_run(session: AsyncSession, watch: Watch, limit: int = 25) -> list[dict[str, Any]]:
    """Unified preview of stored listings or offers covered by a watch."""
    if watch.type == WatchType.PROMOTION.value:
        from pricewatch.promos.chains import chain_name
        from pricewatch.promos.watch import criteria_of, match

        _, rows = await match(session, criteria_of(watch), limit=limit)
        return [
            {
                "kind": "promotion",
                "id": p.id,
                "title": p.title,
                "url": p.url,
                "price_eur": p.price_eur,
                "source_name": chain_name(p.chain),
                "seller": f"−{round(p.discount_pct)}%" if p.discount_pct else None,
            }
            for p in rows
        ]
    source_names = {
        source_id: name
        for source_id, name in (await session.execute(sa.select(Source.id, Source.name))).all()
    }
    out: list[dict[str, Any]] = []
    if watch.type != WatchType.PRODUCT.value:
        for listing in await _dry_run_listings(session, watch, limit):
            out.append(
                {
                    "kind": "listing",
                    "id": listing.id,
                    "title": listing.title,
                    "url": listing.url,
                    "price_eur": listing.price_eur,
                    "source_name": source_names.get(listing.source_id, "Unknown source"),
                    "seller": listing.seller,
                }
            )
    if watch.type in (WatchType.SEARCH.value, WatchType.PRODUCT.value) and len(out) < limit:
        stmt = sa.select(Offer).where(Offer.is_active.is_(True))
        if watch.source_ids:
            stmt = stmt.where(Offer.source_id.in_(watch.source_ids))
        if watch.type == WatchType.PRODUCT.value:
            stmt = stmt.where(Offer.product_id == watch.product_id)
        landed = Offer.landed_eur
        rows = list((await session.execute(stmt.order_by(landed).limit(500))).scalars())
        for offer in rows:
            if watch.type == WatchType.SEARCH.value and not watch_matches_search_offer(
                watch, offer
            ):
                continue
            landed = offer.landed_eur
            out.append(
                {
                    "kind": "offer",
                    "id": offer.id,
                    "title": offer.title,
                    "url": offer.url,
                    "price_eur": landed,
                    "source_name": source_names.get(offer.source_id, "Unknown source"),
                    "seller": offer.seller,
                }
            )
            if len(out) >= limit:
                break
    return out


async def backfill_watch(session: AsyncSession, watch: Watch, limit: int = 10) -> int:
    """Alert on already-stored listings that match a newly created watch.

    Without this, creating a watch is silent until the next crawl finds
    something new, which reads as broken.
    """
    matches = await _dry_run_listings(session, watch, limit=limit)
    queued = 0
    for listing in matches:
        key = f"w{watch.id}:l{listing.id}:new"
        if await _queue(
            session,
            watch,
            "new_listing",
            key,
            _listing_payload(listing, ChangeEvent(kind="new_listing")),
        ):
            queued += 1
    if queued:
        logger.info("Backfilled {} notifications for new watch '{}'", queued, watch.name)
    return queued
