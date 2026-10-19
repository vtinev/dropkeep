"""Orchestration: run a source, run a watch, refresh watched offers, search.

This is where an adapter's output becomes durable state and, if warranted, a
Telegram message. Every entry point records a `ScrapeRun` so the Sources page
can show what happened and why.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import sqlalchemy as sa
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from pricewatch.adapters.base import BaseAdapter, all_adapters, get_adapter
from pricewatch.config import settings
from pricewatch.core.db import session_scope
from pricewatch.core.enums import ListingKind, RunStatus, SourceKind, WatchType
from pricewatch.core.models import Listing, Offer, ScrapeRun, Source, Watch, utcnow
from pricewatch.core.schemas import Filters, RawItem, SearchResult
from pricewatch.core.text import search_relevance
from pricewatch.llm.extraction import enrich_listing_item
from pricewatch.llm.matching import mark_reposts, match_offer
from pricewatch.scraping import pipeline
from pricewatch.watches.engine import evaluate_events


# --------------------------------------------------------------------------
# Source registry sync
# --------------------------------------------------------------------------
async def sync_sources(session: AsyncSession) -> int:
    """Create/refresh `sources` rows from adapter specs.

    User edits (enabled, rate limit, schedule) are preserved - only descriptive
    fields are overwritten, so re-syncing never undoes a deliberate change.
    """
    created = 0
    for adapter in all_adapters().values():
        spec = adapter.spec
        source = (
            await session.execute(sa.select(Source).where(Source.slug == spec.slug))
        ).scalar_one_or_none()
        if source is None:
            source = Source(
                slug=spec.slug,
                name=spec.name,
                kind=spec.kind.value,
                base_url=spec.base_url,
                country=spec.country,
                default_tier=spec.default_tier.value,
                rate_limit_rps=spec.rate_limit_rps,
                schedule_minutes=spec.schedule_minutes,
                cache_ttl_seconds=spec.cache_ttl_seconds,
                # Opt-in sources start disabled: scraping them carries account
                # or ToS risk the user must accept deliberately.
                enabled=spec.enabled and not spec.opt_in,
                config={**spec.config, "opt_in": spec.opt_in, "notes": spec.notes},
            )
            session.add(source)
            created += 1
        else:
            source.name = spec.name
            source.kind = spec.kind.value
            source.base_url = spec.base_url
            source.config = {
                **(source.config or {}),
                **spec.config,
                "opt_in": spec.opt_in,
                "notes": spec.notes,
            }
    await session.flush()
    return created


async def normalize_property_catalog(session: AsyncSession) -> int:
    """Upgrade older portal-specific property labels to canonical filters."""
    from pricewatch.adapters._bg_realestate import (
        canonical_property_type,
        rooms_from_digit,
        rooms_from_word,
        utility_availability,
    )

    listings = list(
        (
            await session.execute(
                sa.select(Listing).where(Listing.kind == ListingKind.REAL_ESTATE.value)
            )
        ).scalars()
    )
    changed = 0
    for listing in listings:
        source_type = listing.property_type
        canonical = canonical_property_type(source_type or listing.title)
        rooms = listing.rooms or rooms_from_digit(source_type) or rooms_from_word(source_type)
        if canonical and canonical != listing.property_type:
            listing.attrs = {**(listing.attrs or {}), "property_type_source": source_type}
            listing.property_type = canonical
            changed += 1
        if rooms and rooms != listing.rooms:
            listing.rooms = rooms
            changed += 1
        if (canonical or listing.property_type) == "plot":
            utilities = utility_availability(listing.title, listing.description, listing.attrs)
            known = {f"has_{name}": value for name, value in utilities.items() if value is not None}
            if known and any((listing.attrs or {}).get(key) != value for key, value in known.items()):
                listing.attrs = {**(listing.attrs or {}), **known}
                changed += 1
    return changed


async def normalize_offer_conditions(session: AsyncSession) -> int:
    """Backfill storefront offers saved before implicit-new normalization."""
    updated = await session.execute(
        sa.update(Offer)
        .where(
            Offer.condition == "unknown",
            Offer.source_id.in_(
                sa.select(Source.id).where(
                    Source.kind.in_((SourceKind.RETAILER.value, SourceKind.AGGREGATOR.value))
                )
            ),
        )
        .values(condition="new")
    )
    return updated.rowcount or 0


async def get_source(session: AsyncSession, slug: str) -> Source | None:
    return (
        await session.execute(sa.select(Source).where(Source.slug == slug))
    ).scalar_one_or_none()


def _apply_rate_limit(source: Source) -> None:
    from pricewatch.scraping.ratelimit import gate

    gate.configure(gate.domain_of(source.base_url), source.rate_limit_rps)


# --------------------------------------------------------------------------
# Running one source
# --------------------------------------------------------------------------
async def _collect(
    adapter: BaseAdapter, query: str | None, filters: Filters, use_search: bool
) -> tuple[list[RawItem], str | None]:
    items: list[RawItem] = []
    error: str | None = None
    try:
        generator = (
            adapter.search(query, filters) if (use_search and query) else adapter.crawl(query, filters)
        )
        async for item in generator:
            if filters.has_water or filters.has_electricity:
                from pricewatch.adapters._bg_realestate import utility_availability

                utilities = utility_availability(item.title, item.description, item.attrs)
                if filters.has_water and utilities["water"] is not True:
                    continue
                if filters.has_electricity and utilities["electricity"] is not True:
                    continue
            items.append(item)
            if len(items) >= filters.limit:
                break
    except Exception as exc:
        logger.exception("Adapter {} raised during collection", adapter.slug)
        error = f"{type(exc).__name__}: {exc}"
    return items, error


# One writer at a time. SQLite has a single write lock; letting parallel
# sources queue here is cheaper than having them hit busy_timeout and fail.
_write_lock = asyncio.Lock()
_EMBED_BATCH = 32


def _embedding_text(item: RawItem, kind: ListingKind | None) -> str:
    # Must match what detect_repost / match_offer would embed themselves.
    if kind is None:
        return item.title
    return f"{item.title} {item.description or ''}"[:2000]


async def _prime_embeddings(
    source_id: int, items: list[RawItem], kind: ListingKind | None
) -> dict[str, bytes]:
    """Embed not-yet-stored items before the write transaction opens.

    Repost detection and product matching need an embedding per new row. Doing
    that lazily inside the ingest transaction meant one local-model call per
    listing while SQLite's write lock was held, which stalled every other
    writer (and failed them after busy_timeout). One batched call up front,
    outside any transaction, keeps the write itself short.
    """
    from pricewatch.llm.embeddings import embed_texts

    if not items:
        return {}
    model = Offer if kind is None else Listing
    ids = [item.external_id for item in items]
    async with session_scope() as session:
        known = set(
            (
                await session.execute(
                    sa.select(model.external_id).where(
                        model.source_id == source_id, model.external_id.in_(ids)
                    )
                )
            ).scalars()
        )
    fresh = [item for item in items if item.external_id not in known]
    out: dict[str, bytes] = {}
    for start in range(0, len(fresh), _EMBED_BATCH):
        batch = fresh[start : start + _EMBED_BATCH]
        try:
            blobs, _ = await embed_texts([_embedding_text(item, kind) for item in batch])
        except Exception:
            logger.exception("Batch embedding failed; rows will embed lazily")
            continue
        out.update(zip((item.external_id for item in batch), blobs, strict=True))
    return out


def _apply_embeddings(rows: list[Any], embeddings: dict[str, bytes]) -> None:
    for row in rows:
        if row.embedding is None and row.external_id in embeddings:
            row.embedding = embeddings[row.external_id]


# Total time one source refresh may spend waiting on the local model. After
# that, the remaining items get deterministic extraction only, so a slow or
# broken model server makes results less rich rather than never arriving.
_ENRICH_BUDGET_SECONDS = 45.0


async def _enrich_listings(items: list[RawItem]) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _ENRICH_BUDGET_SECONDS
    for item in items:
        # Search/category pages usually contain only a short summary. Asking
        # the LLM to invent absent floor/year fields for every card is slow and
        # cannot improve on the adapter's structured city/type/area data.
        # Reserve AI for genuinely rich advert text; deterministic Bulgarian
        # extraction still always runs.
        remaining = deadline - loop.time()
        use_llm = len(item.description or "") >= 300 and remaining > 0
        try:
            if use_llm:
                try:
                    await asyncio.wait_for(enrich_listing_item(item, use_llm=True), remaining)
                    continue
                except TimeoutError:
                    logger.warning("AI enrichment budget spent; using rules for the rest")
            await enrich_listing_item(item, use_llm=False)
        except Exception:
            logger.exception("Enrichment failed for {}", item.external_id)


async def run_source(
    slug: str,
    *,
    query: str | None = None,
    filters: Filters | None = None,
    trigger: str = "schedule",
    use_search: bool = True,
    evaluate: bool = True,
) -> dict[str, Any]:
    """Crawl one source and persist the result. Never raises."""
    filters = filters or Filters()
    adapter = get_adapter(slug)
    if adapter is None:
        return {"error": f"no adapter '{slug}'"}
    if adapter.spec.kind is SourceKind.CHAIN:
        from pricewatch.promos.service import run_chain_source

        return await run_chain_source(slug, trigger=trigger)

    async with session_scope() as session:
        source = await get_source(session, slug)
        if source is None:
            await sync_sources(session)
            source = await get_source(session, slug)
        if source is None:
            return {"error": f"no source row for '{slug}'"}
        if not source.enabled and trigger == "schedule":
            return {"skipped": "disabled"}
        if source.cooldown_until and source.cooldown_until > utcnow() and trigger == "schedule":
            return {"skipped": "cooldown"}

        _apply_rate_limit(source)
        run = ScrapeRun(source_id=source.id, trigger=trigger, tier_used=source.default_tier)
        session.add(run)
        await session.flush()
        run_id = run.id
        source_id = source.id
        runtime_tier = source.default_tier
        runtime_ttl = source.cache_ttl_seconds
        kind = ListingKind(source.kind) if source.kind == SourceKind.REAL_ESTATE.value else None
        if adapter.produces_listings:
            kind = adapter.listing_kind

    adapter.degraded = False
    before = adapter.fetcher.requests_made
    with adapter.fetch_config(runtime_tier, runtime_ttl):
        items, error = await _collect(adapter, query, filters, use_search)
    requests_made = adapter.fetcher.requests_made - before

    # Real-estate items get their structured fields filled in before storage so
    # criteria filtering has something to match on.
    if kind is ListingKind.REAL_ESTATE:
        await _enrich_listings(items)

    embeddings = await _prime_embeddings(source_id, items, kind)

    async with _write_lock, session_scope() as session:
        source = await session.get(Source, source_id)
        run = await session.get(ScrapeRun, run_id)
        stats = pipeline.IngestStats()
        if items:
            stats = await pipeline.ingest(session, source, items, kind)

        # Match new offers to canonical products.
        if kind is None and stats.events:
            new_offer_ids = [e.offer_id for e in stats.events if e.kind == "new_offer" and e.offer_id]
            for offer_id in new_offer_ids:
                offer = await session.get(Offer, offer_id)
                if offer is not None:
                    _apply_embeddings([offer], embeddings)
                    try:
                        await match_offer(session, offer)
                    except Exception:
                        logger.exception("Matching failed for offer {}", offer_id)

        # Flag reposts so bumped ads do not masquerade as new listings.
        if kind is not None and stats.events:
            new_ids = [e.listing_id for e in stats.events if e.kind == "new_listing" and e.listing_id]
            if new_ids:
                listings = list(
                    (
                        await session.execute(sa.select(Listing).where(Listing.id.in_(new_ids)))
                    ).scalars()
                )
                _apply_embeddings(listings, embeddings)
                reposts = await mark_reposts(session, listings)
                if reposts:
                    logger.info("{}: suppressed {} reposts", slug, reposts)

        queued = 0
        if evaluate and stats.events:
            queued = await evaluate_events(session, stats.events)

        blocked = bool(error and "block" in error.lower())
        if adapter.degraded or (not items and not error):
            status = RunStatus.DEGRADED if adapter.degraded else RunStatus.OK
        elif error:
            status = RunStatus.BLOCKED if blocked else RunStatus.ERROR
        else:
            status = RunStatus.OK

        run.finished_at = utcnow()
        run.status = status.value
        run.items_found = stats.found
        run.items_new = stats.new
        run.items_changed = stats.changed
        run.requests_made = requests_made
        run.errors = ([error] if error else []) + stats.errors[:20]
        run.notes = f"queued {queued} notifications" if queued else None

        source.last_run_at = utcnow()
        source.last_status = status.value
        if status in (RunStatus.BLOCKED, RunStatus.ERROR):
            source.consecutive_blocks += 1
            if source.consecutive_blocks >= settings.block_cooldown_threshold:
                source.cooldown_until = utcnow() + timedelta(hours=settings.block_cooldown_hours)
                logger.warning(
                    "{} put in cooldown until {}", slug, source.cooldown_until.isoformat()
                )
                from pricewatch.notify.telegram import notify_owner

                await notify_owner(
                    session,
                    f"Source <b>{source.name}</b> blocked {source.consecutive_blocks}× — "
                    f"paused for {settings.block_cooldown_hours}h.",
                )
        else:
            source.consecutive_blocks = 0
            source.cooldown_until = None
        source.needs_attention = adapter.degraded
        await session.flush()
        from pricewatch.tasks.health import check_source_health

        await check_source_health(session, source)

        result = {
            "source": slug,
            "status": status.value,
            "found": stats.found,
            "new": stats.new,
            "changed": stats.changed,
            "requests": requests_made,
            "queued_notifications": queued,
            "degraded": adapter.degraded,
            "error": error,
        }

    logger.info("run_source {}: {}", slug, result)
    return result


# --------------------------------------------------------------------------
# Watches
# --------------------------------------------------------------------------
def filters_from_watch(watch: Watch) -> Filters:
    criteria = dict(watch.criteria or {})
    known = set(Filters.model_fields)
    return Filters(**{k: v for k, v in criteria.items() if k in known and v not in (None, "")})


async def _sources_for_watch(session: AsyncSession, watch: Watch) -> list[str]:
    stmt = sa.select(Source.slug).where(Source.enabled.is_(True))
    if watch.source_ids:
        stmt = stmt.where(Source.id.in_(watch.source_ids))
    elif watch.type == WatchType.REAL_ESTATE.value:
        stmt = stmt.where(Source.kind == SourceKind.REAL_ESTATE.value)
    else:
        stmt = stmt.where(Source.kind.not_in((SourceKind.REAL_ESTATE.value, SourceKind.CHAIN.value)))
    return list((await session.execute(stmt)).scalars())


async def run_watch(watch_id: int) -> dict[str, Any]:
    """Crawl every source relevant to one watch."""
    async with session_scope() as session:
        watch = await session.get(Watch, watch_id)
        if watch is None or not watch.enabled:
            return {"skipped": "missing or disabled"}
        slugs = await _sources_for_watch(session, watch)
        query = watch.query
        filters = filters_from_watch(watch)
        watch.last_checked_at = utcnow()

    if watch.type == WatchType.PRODUCT.value:
        return await refresh_product_watch(watch_id)
    if watch.type == WatchType.PROMOTION.value:
        from pricewatch.promos.watch import run_promotion_watch

        return await run_promotion_watch(watch_id)

    results = []
    for slug in slugs:
        results.append(
            await run_source(
                slug, query=query, filters=filters, trigger="watch", use_search=bool(query)
            )
        )
    return {"watch_id": watch_id, "sources": len(slugs), "results": results}


async def refresh_product_watch(watch_id: int) -> dict[str, Any]:
    """Refresh exactly the offer URLs selected by one product watch."""
    async with session_scope() as session:
        watch = await session.get(Watch, watch_id)
        if (
            watch is None
            or not watch.enabled
            or watch.type != WatchType.PRODUCT.value
            or watch.product_id is None
        ):
            return {"skipped": "missing, disabled, or not a product watch"}
        stmt = (
            sa.select(
                Offer.id,
                Offer.url,
                Source.slug,
                Source.default_tier,
                Source.cache_ttl_seconds,
            )
            .join(Source, Source.id == Offer.source_id)
            .where(
                Offer.product_id == watch.product_id,
                Offer.is_active.is_(True),
                Source.enabled.is_(True),
            )
        )
        if watch.source_ids:
            stmt = stmt.where(Offer.source_id.in_(watch.source_ids))
        rows = list((await session.execute(stmt)).all())
        watch.last_checked_at = utcnow()

    refreshed = 0
    event_count = 0
    for row in rows:
        adapter = get_adapter(row.slug)
        if adapter is None:
            continue
        try:
            with adapter.fetch_config(row.default_tier, row.cache_ttl_seconds):
                item = await adapter.fetch_item(row.url)
        except Exception:
            logger.exception("fetch_item failed for {}", row.url)
            continue
        if item is None:
            continue
        async with session_scope() as session:
            source = await get_source(session, row.slug)
            if source is None:
                continue
            stats = await pipeline.ingest(session, source, [item], None)
            if stats.events:
                await evaluate_events(session, stats.events)
                event_count += len(stats.events)
            refreshed += 1
    return {"watch_id": watch_id, "refreshed": refreshed, "events": event_count}


async def run_property_refresh(slugs: list[str], filters: Filters) -> list[dict[str, Any]]:
    """One-off property browse refresh without creating a permanent watch."""
    results = []
    for slug in slugs:
        results.append(
            await run_source(
                slug,
                filters=filters,
                trigger="manual",
                use_search=False,
            )
        )
    return results


async def refresh_watched_offers(limit: int = 100) -> dict[str, Any]:
    """Re-fetch the offer pages behind product watches.

    Only watched products are refreshed - this is what keeps Amazon requests
    down to a handful per day instead of a crawl.
    """
    async with session_scope() as session:
        product_ids = list(
            (
                await session.execute(
                    sa.select(Watch.product_id).where(
                        Watch.enabled.is_(True),
                        Watch.type == WatchType.PRODUCT.value,
                        Watch.product_id.is_not(None),
                    )
                )
            ).scalars()
        )
        if not product_ids:
            return {"refreshed": 0}
        rows = list(
            (
                await session.execute(
                    sa.select(Offer.id, Offer.url, Source.slug)
                    .join(Source, Source.id == Offer.source_id)
                    .where(
                        Offer.product_id.in_(product_ids),
                        Offer.is_active.is_(True),
                        Source.enabled.is_(True),
                    )
                    .limit(limit)
                )
            ).all()
        )

    refreshed = 0
    events = []
    for row in rows:
        adapter = get_adapter(row.slug)
        if adapter is None:
            continue
        try:
            item = await adapter.fetch_item(row.url)
        except Exception:
            logger.exception("fetch_item failed for {}", row.url)
            continue
        if item is None:
            continue
        async with session_scope() as session:
            source = await get_source(session, row.slug)
            if source is None:
                continue
            stats = await pipeline.ingest(session, source, [item], None)
            events.extend(stats.events)
            refreshed += 1

    if events:
        async with session_scope() as session:
            await evaluate_events(session, events)
    return {"refreshed": refreshed, "events": len(events)}


# --------------------------------------------------------------------------
# Federated live search
# --------------------------------------------------------------------------
def _to_result(item: RawItem, source: Source, query: str = "") -> SearchResult:
    from pricewatch.core.currency import to_eur

    price_eur = to_eur(item.price, item.currency)
    shipping_eur = to_eur(item.shipping, item.currency)
    return SearchResult(
        kind="listing" if source.kind in (SourceKind.MARKETPLACE, SourceKind.REAL_ESTATE) else "offer",
        source_slug=source.slug,
        source_name=source.name,
        title=item.title,
        url=item.url,
        price=item.price,
        currency=item.currency,
        price_eur=(
            float(price_eur + (shipping_eur or 0)) if price_eur is not None else None
        ),
        image_url=item.image_url,
        condition=item.condition.value,
        location=item.location or item.city,
        seller=item.seller,
        posted_at=item.posted_at,
        relevance_score=search_relevance(query, item.title),
    )


# Background persistence of live-search results. Holding references keeps the
# tasks from being garbage-collected mid-flight; the lock serialises writers
# so parallel sources do not fight over SQLite's single write lock.
_background: set[asyncio.Task[Any]] = set()


def _spawn(coro) -> asyncio.Task[Any]:
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task


async def _persist_search_items(slug: str, adapter: BaseAdapter, items: list[RawItem]) -> None:
    try:
        kind = adapter.listing_kind
        async with session_scope() as session:
            source = await get_source(session, slug)
            if source is None:
                return
            source_id = source.id
        embeddings = await _prime_embeddings(source_id, items, kind)
        async with _write_lock, session_scope() as session:
            source = await session.get(Source, source_id)
            stats = await pipeline.ingest(session, source, items, kind)
            if kind is None:
                new_offer_ids = [
                    event.offer_id
                    for event in stats.events
                    if event.kind == "new_offer" and event.offer_id
                ]
                for offer_id in new_offer_ids:
                    offer = await session.get(Offer, offer_id)
                    if offer is not None:
                        _apply_embeddings([offer], embeddings)
                        await match_offer(session, offer)
            if stats.events:
                await evaluate_events(session, stats.events)
    except Exception:
        logger.exception("Persisting search results failed for {}", slug)


async def search_source(
    slug: str, query: str, filters: Filters
) -> tuple[str, list[SearchResult], str | None]:
    """One source's contribution to a federated search, for SSE streaming."""
    adapter = get_adapter(slug)
    if adapter is None:
        return slug, [], "no adapter"
    async with session_scope() as session:
        source = await get_source(session, slug)
        if source is None or not source.enabled:
            return slug, [], "disabled"
        _apply_rate_limit(source)
        snapshot = source
        runtime_tier = source.default_tier
        runtime_ttl = source.cache_ttl_seconds

    with adapter.fetch_config(runtime_tier, runtime_ttl):
        items, error = await _collect(adapter, query, filters, use_search=True)
    results = [
        result
        for item in items
        if (result := _to_result(item, snapshot, query)).relevance_score > 0
        and _passes(result, filters)
    ]

    # Persist opportunistically: a search is free data collection, and it means
    # the next visit already has history for these items. Saving (and product
    # matching, which may call the LLM) runs in the background so the browser
    # gets this source's results as soon as the portal answers.
    if items:
        _spawn(_persist_search_items(slug, adapter, items))

    return slug, results, error


async def federated_search(
    query: str, filters: Filters, slugs: list[str] | None = None
) -> dict[str, Any]:
    """Blocking variant of the SSE search, used by the bot's /price command."""
    async with session_scope() as session:
        stmt = sa.select(Source.slug).where(Source.enabled.is_(True))
        if slugs:
            stmt = stmt.where(Source.slug.in_(slugs))
        elif filters.kind == ListingKind.REAL_ESTATE:
            stmt = stmt.where(Source.kind == SourceKind.REAL_ESTATE.value)
        else:
            stmt = stmt.where(Source.kind.not_in((SourceKind.REAL_ESTATE.value, SourceKind.CHAIN.value)))
        targets = list((await session.execute(stmt)).scalars())

    gathered = await asyncio.gather(
        *[search_source(slug, query, filters) for slug in targets], return_exceptions=True
    )
    results: list[SearchResult] = []
    errors: dict[str, str] = {}
    for outcome in gathered:
        if isinstance(outcome, BaseException):
            logger.warning("Search task failed: {}", outcome)
            continue
        slug, items, error = outcome
        results.extend(items)
        if error:
            errors[slug] = error

    results = [r for r in results if _passes(r, filters)]
    results.sort(key=lambda r: (-r.relevance_score, r.price_eur is None, r.price_eur or 0))
    return {"results": results[: filters.limit], "errors": errors, "sources": len(targets)}


def _passes(result: SearchResult, filters: Filters) -> bool:
    if filters.min_price_eur is not None and (
        result.price_eur is None or result.price_eur < filters.min_price_eur
    ):
        return False
    if filters.max_price_eur is not None and (
        result.price_eur is None or result.price_eur > filters.max_price_eur
    ):
        return False
    return not (
        filters.condition and result.condition not in (filters.condition.value, "unknown")
    )


# --------------------------------------------------------------------------
# Housekeeping
# --------------------------------------------------------------------------
async def housekeeping() -> dict[str, Any]:
    """Nightly: expire stale rows, prune the HTTP cache, back up the database."""
    from pricewatch.scraping.cache import cache

    stale_offers = stale_listings = 0
    async with session_scope() as session:
        for source in (await session.execute(sa.select(Source))).scalars():
            stale_offers += await pipeline.mark_stale_offers(session, source)
            stale_listings += await pipeline.mark_stale_listings(session, source)

    async with _write_lock, session_scope() as session:
        pruned = await prune_promotions(session)

    purged = cache.purge()
    backup = await backup_database()
    return {
        "stale_offers": stale_offers,
        "stale_listings": stale_listings,
        "pruned": pruned,
        "cache_files_purged": purged,
        "backup": backup,
    }


PROMO_KEEP_DAYS = 90
ALERT_KEEP_DAYS = 30


async def prune_promotions(session: AsyncSession) -> dict[str, int]:
    """Drop promotions and brochures that ended long ago. Their prices live on
    in the compact price history, which is pruned on its own, slower clock."""
    from pricewatch.core.models import Brochure, Promotion, PromotionAlert
    from pricewatch.promos import history
    from pricewatch.promos.service import today

    cutoff = (utcnow() - timedelta(days=PROMO_KEEP_DAYS)).replace(tzinfo=None)
    counts = {}
    for name, model in (("promotions", Promotion), ("brochures", Brochure)):
        result = await session.execute(
            sa.delete(model).where(model.is_active.is_(False), model.last_seen_at < cutoff)
        )
        counts[name] = result.rowcount or 0
    result = await session.execute(
        sa.delete(PromotionAlert).where(
            sa.or_(
                PromotionAlert.valid_to < today() - timedelta(days=ALERT_KEEP_DAYS),
                # Undated offers: forget after half a year.
                PromotionAlert.created_at < cutoff - timedelta(days=90),
            )
        )
    )
    counts["promotion_alerts"] = result.rowcount or 0
    counts["price_history"] = await history.prune(session, today())
    return counts


async def recover_stale_runs(hours: int = 2) -> int:
    """Mark scrape runs abandoned by a crash or restart as interrupted."""
    cutoff = utcnow() - timedelta(hours=hours)
    async with session_scope() as session:
        result = await session.execute(
            sa.update(ScrapeRun)
            .where(ScrapeRun.status == RunStatus.RUNNING.value, ScrapeRun.started_at < cutoff)
            .values(
                status=RunStatus.ERROR.value,
                finished_at=utcnow(),
                notes="interrupted before completion",
            )
        )
        return result.rowcount or 0


async def backup_database(keep: int = 14) -> str | None:
    """Copy the SQLite file to data/backups and retain the newest `keep`."""
    import shutil
    from datetime import datetime

    if not settings.is_sqlite:
        return None
    db_path = settings.data_dir / "pricewatch.db"
    if not db_path.exists():
        return None
    backups = settings.data_dir / "backups"
    backups.mkdir(exist_ok=True, mode=0o700)
    backups.chmod(0o700)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = backups / f"pricewatch-{stamp}.db"
    try:
        # VACUUM INTO produces a consistent copy even while WAL writes continue.
        from pricewatch.core.db import get_engine

        async with get_engine().begin() as conn:
            await conn.exec_driver_sql(f"VACUUM INTO '{target}'")
    except Exception as exc:
        logger.warning("VACUUM INTO failed ({}), falling back to file copy", exc)
        shutil.copy2(db_path, target)
    target.chmod(0o600)

    existing = sorted(backups.glob("pricewatch-*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in existing[keep:]:
        old.unlink(missing_ok=True)
    return str(target)
