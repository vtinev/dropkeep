"""Orchestration: run a source, run a watch, refresh watched offers, search.

This is where an adapter's output becomes durable state and, if warranted, a
Telegram message. Every entry point records a `ScrapeRun` so the Sources page
can show what happened and why.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from dropkeep.adapters.base import BaseAdapter, get_adapter
from dropkeep.config import settings
from dropkeep.core.db import session_scope
from dropkeep.core.enums import ListingKind, RunStatus, SourceKind, WatchType
from dropkeep.core.models import Listing, Offer, ScrapeRun, Source, Watch, utcnow
from dropkeep.core.schemas import Filters, RawItem, SearchResult
from dropkeep.core.text import search_relevance
from dropkeep.llm.extraction import enrich_listing_item
from dropkeep.llm.matching import mark_reposts, match_offer
from dropkeep.scraping import pipeline
from dropkeep.watches.engine import evaluate_events


# --------------------------------------------------------------------------
# Source registry sync
# --------------------------------------------------------------------------
async def sync_sources(session: AsyncSession) -> int:
    """Create/refresh `sources` rows from adapter specs.

    Existing sources keep their identities and settings. New sources are
    installed explicitly from packs.
    """
    from dropkeep.packs.service import adopt_existing_sources, refresh_runtime

    # Existing source rows are authoritative. New installations start empty;
    # sources are added explicitly through pack installation.
    await adopt_existing_sources(session)
    await refresh_runtime(session)
    return 0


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
    from dropkeep.scraping.ratelimit import gate

    gate.configure(gate.domain_of(source.base_url), source.rate_limit_rps)


# --------------------------------------------------------------------------
# Running one source
# --------------------------------------------------------------------------
async def _collect(
    adapter: BaseAdapter, query: str | None, filters: Filters, use_search: bool
) -> tuple[list[RawItem], str | None]:
    items: list[RawItem] = []
    seen: set[str] = set()
    error: str | None = None
    if missing := adapter.missing_settings():
        return items, f"Needs setup: add {', '.join(missing)} under this source on the Sources page"
    try:
        # Portals search one property type at a time; several types run in turn.
        for part in filters.per_property_type():
            collected = 0
            generator = (
                adapter.search(query, part)
                if (use_search and query)
                else adapter.crawl(query, part)
            )
            async for item in generator:
                if part.has_water or part.has_electricity:
                    from dropkeep.adapters._bg_realestate import utility_availability

                    utilities = utility_availability(item.title, item.description, item.attrs)
                    if part.has_water and utilities["water"] is not True:
                        continue
                    if part.has_electricity and utilities["electricity"] is not True:
                        continue
                if part.region:
                    from dropkeep.core.property_locations import matches_location

                    if not matches_location(item, part.region, part.city):
                        continue
                    item.attrs["region"] = part.region
                if item.url in seen:
                    continue
                seen.add(item.url)
                items.append(item)
                collected += 1
                if collected >= part.limit:
                    break
    except Exception as exc:  # noqa: BLE001 - keep other items and jobs running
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
    from dropkeep.llm.embeddings import embed_texts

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
        except Exception:  # noqa: BLE001 - keep other items and jobs running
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
        except Exception:  # noqa: BLE001 - keep other items and jobs running
            logger.exception("Enrichment failed for {}", item.external_id)


async def _match_new_offers(
    session: AsyncSession, events: list[pipeline.ChangeEvent], embeddings: dict[str, bytes]
) -> None:
    """Match each newly seen offer to a canonical product; one failure skips only that offer."""
    new_offer_ids = [e.offer_id for e in events if e.kind == "new_offer" and e.offer_id]
    for offer_id in new_offer_ids:
        offer = await session.get(Offer, offer_id)
        if offer is None:
            continue
        _apply_embeddings([offer], embeddings)
        try:
            await match_offer(session, offer)
        except Exception:  # noqa: BLE001 - keep other items and jobs running
            logger.exception("Matching failed for offer {}", offer_id)


async def _flag_reposts(
    session: AsyncSession,
    slug: str,
    events: list[pipeline.ChangeEvent],
    embeddings: dict[str, bytes],
) -> None:
    """Flag reposts so bumped ads do not masquerade as new listings."""
    new_ids = [e.listing_id for e in events if e.kind == "new_listing" and e.listing_id]
    if not new_ids:
        return
    listings = list(
        (await session.execute(sa.select(Listing).where(Listing.id.in_(new_ids)))).scalars()
    )
    _apply_embeddings(listings, embeddings)
    reposts = await mark_reposts(session, listings)
    if reposts:
        logger.info("{}: suppressed {} reposts", slug, reposts)


def _run_status(degraded: bool, error: str | None) -> RunStatus:
    """Return the outcome of a run from what the adapter reported."""
    if degraded:
        return RunStatus.DEGRADED
    if not error:
        return RunStatus.OK
    return RunStatus.BLOCKED if "block" in error.lower() else RunStatus.ERROR


def _record_run(
    run: ScrapeRun,
    status: RunStatus,
    stats: pipeline.IngestStats,
    requests_made: int,
    error: str | None,
    queued: int,
) -> None:
    """Fill in the finished run's outcome and counts."""
    run.finished_at = utcnow()
    run.status = status.value
    run.items_found = stats.found
    run.items_new = stats.new
    run.items_changed = stats.changed
    run.requests_made = requests_made
    run.errors = ([error] if error else []) + stats.errors[:20]
    run.notes = f"queued {queued} notifications" if queued else None


async def _update_source_health(
    session: AsyncSession, slug: str, source: Source, status: RunStatus, degraded: bool
) -> None:
    """Track consecutive failures, pause a source that keeps failing, and check its health."""
    source.last_run_at = utcnow()
    source.last_status = status.value
    if status in (RunStatus.BLOCKED, RunStatus.ERROR):
        source.consecutive_blocks += 1
        if source.consecutive_blocks >= settings.block_cooldown_threshold:
            source.cooldown_until = utcnow() + timedelta(hours=settings.block_cooldown_hours)
            logger.warning("{} put in cooldown until {}", slug, source.cooldown_until.isoformat())
            from dropkeep.notify.telegram import notify_owner

            await notify_owner(
                session,
                f"Source <b>{source.name}</b> blocked {source.consecutive_blocks}× - "
                f"paused for {settings.block_cooldown_hours}h.",
            )
    else:
        source.consecutive_blocks = 0
        source.cooldown_until = None
    source.needs_attention = degraded
    await session.flush()
    from dropkeep.tasks.health import check_source_health

    await check_source_health(session, source)


def _listing_kind(source: Source, adapter: BaseAdapter) -> ListingKind | None:
    """Return what kind of listing the source produces, or None for product offers."""
    if adapter.produces_listings:
        return adapter.listing_kind
    return ListingKind(source.kind) if source.kind == SourceKind.REAL_ESTATE.value else None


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
        from dropkeep.promos.service import run_chain_source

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
        if trigger == "schedule" and source.in_cooldown:
            return {"skipped": "cooldown"}

        _apply_rate_limit(source)
        run = ScrapeRun(source_id=source.id, trigger=trigger, tier_used=source.default_tier)
        session.add(run)
        await session.flush()
        run_id = run.id
        source_id = source.id
        runtime_tier = source.default_tier
        runtime_ttl = source.cache_ttl_seconds
        kind = _listing_kind(source, adapter)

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
        if kind is None:
            await _match_new_offers(session, stats.events, embeddings)
        else:
            await _flag_reposts(session, slug, stats.events, embeddings)
        queued = 0
        if evaluate and stats.events:
            queued = await evaluate_events(session, stats.events)
        status = _run_status(adapter.degraded, error)
        _record_run(run, status, stats, requests_made, error, queued)
        await _update_source_health(session, slug, source, status, adapter.degraded)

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
        stmt = stmt.where(
            Source.kind.not_in((SourceKind.REAL_ESTATE.value, SourceKind.CHAIN.value))
        )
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
        from dropkeep.promos.watch import run_promotion_watch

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
        except Exception:  # noqa: BLE001 - keep other items and jobs running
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


# --------------------------------------------------------------------------
# Federated live search
# --------------------------------------------------------------------------
def _to_result(item: RawItem, source: Source, query: str = "") -> SearchResult:
    from dropkeep.core.currency import to_eur

    price_eur = to_eur(item.price, item.currency)
    shipping_eur = to_eur(item.shipping, item.currency)
    return SearchResult(
        kind="listing"
        if source.kind in (SourceKind.MARKETPLACE, SourceKind.REAL_ESTATE)
        else "offer",
        source_slug=source.slug,
        source_name=source.name,
        title=item.title,
        url=item.url,
        price=item.price,
        currency=item.currency,
        price_eur=(float(price_eur + (shipping_eur or 0)) if price_eur is not None else None),
        image_url=item.image_url,
        condition=item.condition.value,
        location=item.location or item.city,
        seller=item.seller,
        posted_at=item.posted_at,
        relevance_score=search_relevance(query, item.title),
        last_seen_at=utcnow(),
        shipping_eur=float(shipping_eur) if shipping_eur is not None else None,
        source_attention=source.needs_attention,
        in_stock=item.in_stock,
    )


# Background persistence of live-search results. Holding references keeps the
# tasks from being garbage-collected mid-flight; the lock serialises writers
# so parallel sources do not fight over SQLite's single write lock.
_background: set[asyncio.Task[Any]] = set()


def _background_done(task: asyncio.Task[Any]) -> None:
    _background.discard(task)
    if not task.cancelled() and (error := task.exception()) is not None:
        logger.opt(exception=error).error("Background task {} failed", task.get_name())


def spawn_background(coro, *, name: str) -> asyncio.Task[Any]:
    task = asyncio.create_task(coro, name=name)
    _background.add(task)
    task.add_done_callback(_background_done)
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
    except Exception:  # noqa: BLE001 - keep other items and jobs running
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
        spawn_background(_persist_search_items(slug, adapter, items), name=f"persist-{slug}")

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
            stmt = stmt.where(
                Source.kind.not_in((SourceKind.REAL_ESTATE.value, SourceKind.CHAIN.value))
            )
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
    return not (filters.condition and result.condition not in (filters.condition.value, "unknown"))


# --------------------------------------------------------------------------
# Housekeeping
# --------------------------------------------------------------------------
async def housekeeping() -> dict[str, Any]:
    """Nightly: expire stale rows, prune the HTTP cache, back up the database."""
    from dropkeep.scraping.cache import cache

    stale_offers = stale_listings = 0
    async with session_scope() as session:
        for source in (await session.execute(sa.select(Source))).scalars():
            stale_offers += await pipeline.mark_stale_offers(session, source)
            stale_listings += await pipeline.mark_stale_listings(session, source)

    async with _write_lock, session_scope() as session:
        pruned = await prune_promotions(session)
        from dropkeep.core.models import Brochure
        from dropkeep.promos.brochure_extract import prune_images

        kept = set((await session.execute(sa.select(Brochure.id))).scalars())
    pruned["brochure_image_dirs"] = await asyncio.to_thread(prune_images, kept)

    purged = await asyncio.to_thread(cache.purge)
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
    from dropkeep.core.models import Brochure, Promotion, PromotionAlert
    from dropkeep.promos import history
    from dropkeep.promos.service import today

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
    """Publish a verified SQLite backup, including committed WAL transactions."""
    import os
    import sqlite3
    import tempfile
    import time
    from contextlib import closing
    from datetime import datetime

    from dropkeep.core.db import get_engine

    if keep < 1:
        raise ValueError("keep must be positive")
    if not settings.is_sqlite:
        return None
    database = get_engine().url.database
    if not database or database == ":memory:":
        return None
    db_path = Path(database).resolve()
    if not db_path.exists():
        return None
    backups = settings.data_dir / "backups"
    backups.mkdir(exist_ok=True, mode=0o700)
    backups.chmod(0o700)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = backups / f"dropkeep-{stamp}.db"

    def copy_and_verify() -> None:
        fd, filename = tempfile.mkstemp(prefix=".backup-", suffix=".db", dir=backups)
        os.close(fd)
        temporary = Path(filename)
        deadline = time.monotonic() + 60

        def progress(_status, _remaining, _total):
            if time.monotonic() > deadline:
                raise TimeoutError("SQLite backup exceeded 60 seconds")

        try:
            with (
                closing(sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True)) as source,
                closing(sqlite3.connect(temporary)) as destination,
            ):
                source.backup(destination, pages=256, progress=progress, sleep=0.05)
                destination.execute("PRAGMA journal_mode=DELETE")
                if destination.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise RuntimeError("Backup failed SQLite integrity check")
                if destination.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Backup contains foreign key violations")
            with temporary.open("rb") as handle:
                os.fsync(handle.fileno())
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
            Path(f"{temporary}-wal").unlink(missing_ok=True)
            Path(f"{temporary}-shm").unlink(missing_ok=True)

    await asyncio.to_thread(copy_and_verify)

    existing = sorted(
        # pricewatch-*.db: backups made before the rename to Dropkeep
        [*backups.glob("dropkeep-*.db"), *backups.glob("pricewatch-*.db")],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in existing[keep:]:
        old.unlink(missing_ok=True)
    return str(target)
