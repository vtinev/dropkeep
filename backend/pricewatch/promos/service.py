"""Collect and store chain promotions.

`run_chain_source` mirrors `tasks.runner.run_source` for chain adapters: it
records a ScrapeRun, keeps source health up to date, and writes under the
runner's single write lock so a refresh never fights other ingests for SQLite.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import sqlalchemy as sa
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from pricewatch.adapters._dates import today
from pricewatch.adapters._promo import ChainAdapter
from pricewatch.adapters.base import get_adapter
from pricewatch.config import settings
from pricewatch.core.currency import to_eur
from pricewatch.core.db import session_scope
from pricewatch.core.enums import RunStatus
from pricewatch.core.models import Brochure, Promotion, ScrapeRun, Source, utcnow
from pricewatch.core.text import normalize
from pricewatch.promos import history
from pricewatch.promos.categorize import categorize
from pricewatch.promos.chains import CHAINS
from pricewatch.promos.schemas import BrochureItem, PromoItem

MAX_PROMOTIONS = 5000
MAX_BROCHURES = 200
RUN_TIMEOUT_SECONDS = 600.0


def _eur(amount: float | None, currency: str) -> float | None:
    if amount is None or amount <= 0:
        return None
    value = to_eur(amount, currency)
    return round(float(value), 2) if value is not None else None


def _discount(price: float | None, old: float | None, stated: float | None) -> float | None:
    if price is not None and old is not None and old > price > 0:
        return round((1 - price / old) * 100, 1)
    if stated is not None and 0 < stated < 100:
        return round(stated, 1)
    return None


def promotion_values(item: PromoItem) -> dict[str, Any]:
    """Column values derived from one adapter item (pure; used by tests)."""
    price_eur = _eur(item.price, item.currency)
    old_eur = _eur(item.old_price, item.currency)
    if old_eur is not None and price_eur is not None and old_eur <= price_eur:
        old_eur = None  # "was" price that is not higher is noise, not a discount
    return {
        "chain": item.chain,
        "title": item.title.strip()[:512],
        "normalized_title": normalize(item.title, drop_stopwords=False)[:512],
        "brand": (item.brand or None) and item.brand[:128],
        "description": item.description,
        "url": item.url,
        "image_url": item.image_url,
        "price": item.price,
        "currency": item.currency,
        "price_eur": price_eur,
        "old_price_eur": old_eur,
        "discount_pct": _discount(price_eur, old_eur, item.discount_pct),
        "unit": (item.unit or None) and item.unit[:64],
        "category": categorize(item.chain, item.title, item.raw_category, item.category_hint).value,
        "raw_category": (item.raw_category or None) and item.raw_category[:256],
        "loyalty": (item.loyalty or None) and item.loyalty[:64],
        "valid_from": item.valid_from,
        "valid_to": item.valid_to,
        "raw": item.raw,
    }


async def ingest_promotions(
    session: AsyncSession,
    source: Source,
    items: list[PromoItem],
    *,
    complete: bool,
    brochure: Brochure | None = None,
) -> dict[str, int]:
    """Upsert promotions. When `complete`, anything this source did not return
    this time is retired - the chain has taken the offer down.

    Rows read out of a brochure PDF (`brochure` given) form their own scope:
    the chain's web run never retires them and they never retire web rows, so
    the two can be refreshed on different schedules.
    """
    now = utcnow()
    scope = (
        Promotion.brochure_id == brochure.id
        if brochure is not None
        else Promotion.brochure_id.is_(None)
    )
    # Retired rows are kept for months; only the ones this run brings back matter.
    incoming = {f"{item.chain}:{item.external_id}"[:256] for item in items}
    existing = {
        row.external_id: row
        for row in (
            await session.execute(
                sa.select(Promotion).where(
                    Promotion.source_id == source.id,
                    scope,
                    sa.or_(Promotion.is_active.is_(True), Promotion.external_id.in_(incoming)),
                )
            )
        ).scalars()
    }
    seen: set[str] = set()
    prices: list[history.Seen] = []
    new = changed = 0
    cutoff = today()
    for item in items:
        key = f"{item.chain}:{item.external_id}"[:256]
        if key in seen or item.chain not in CHAINS:
            continue
        if item.valid_to is not None and item.valid_to < cutoff and key not in existing:
            continue  # already over; never worth a new row
        seen.add(key)
        values = promotion_values(item)
        prices.append(
            history.Seen(
                chain=item.chain,
                key=history.product_key(values["normalized_title"], values["loyalty"]),
                price_eur=values["price_eur"],
                old_price_eur=values["old_price_eur"],
            )
        )
        row = existing.get(key)
        if row is None:
            session.add(
                Promotion(
                    source_id=source.id,
                    external_id=key,
                    brochure_id=brochure.id if brochure is not None else None,
                    **values,
                )
            )
            new += 1
            continue
        if row.price_eur != values["price_eur"] or not row.is_active:
            changed += 1
        for field, value in values.items():
            setattr(row, field, value)
        row.is_active = True
        row.last_seen_at = now

    retired = 0
    for key, row in existing.items():
        if not row.is_active:
            continue
        if (complete and key not in seen) or (row.valid_to is not None and row.valid_to < cutoff):
            row.is_active = False
            retired += 1
    price_changes = await history.record(session, prices, cutoff)
    from pricewatch.promos.query import forget_primary_sources  # query imports this module

    forget_primary_sources()
    return {
        "found": len(seen),
        "new": new,
        "changed": changed,
        "retired": retired,
        "price_changes": price_changes,
    }


async def ingest_brochures(
    session: AsyncSession, source: Source, items: list[BrochureItem], *, complete: bool
) -> dict[str, int]:
    now = utcnow()
    existing = {
        row.external_id: row
        for row in (
            await session.execute(sa.select(Brochure).where(Brochure.source_id == source.id))
        ).scalars()
    }
    seen: set[str] = set()
    new = 0
    cutoff = today()
    for item in items:
        key = f"{item.chain}:{item.external_id}"[:256]
        if key in seen or item.chain not in CHAINS:
            continue
        if item.valid_to is not None and item.valid_to < cutoff and key not in existing:
            continue
        seen.add(key)
        values = item.model_dump()
        values["external_id"] = key
        values["title"] = values["title"].strip()[:512]
        row = existing.get(key)
        if row is None:
            session.add(Brochure(source_id=source.id, **values))
            new += 1
            continue
        for field, value in values.items():
            setattr(row, field, value)
        row.is_active = True
        row.last_seen_at = now
    for key, row in existing.items():
        if row.is_active and (
            (complete and key not in seen) or (row.valid_to is not None and row.valid_to < cutoff)
        ):
            row.is_active = False
    return {"found": len(seen), "new": new}


async def _drain(gen, limit: int, errors: list[str], label: str) -> tuple[list, bool]:
    """Collect up to `limit` items; returns (items, finished_cleanly)."""
    out: list = []
    try:
        async for item in gen:
            out.append(item)
            if len(out) >= limit:
                logger.warning("{}: stopped at {} items", label, limit)
                break
        return out, True
    except Exception as exc:  # noqa: BLE001 - record a failed promotion refresh
        logger.exception("{} failed", label)
        errors.append(f"{label}: {type(exc).__name__}: {exc}")
        return out, False


async def collect(
    adapter: ChainAdapter,
) -> tuple[list[PromoItem], list[BrochureItem], list[str], bool, bool]:
    errors: list[str] = []
    promos, promos_ok = await _drain(adapter.promotions(), MAX_PROMOTIONS, errors, "promotions")
    brochures, brochures_ok = await _drain(adapter.brochures(), MAX_BROCHURES, errors, "brochures")
    return promos, brochures, errors, promos_ok, brochures_ok


async def run_chain_source(slug: str, *, trigger: str = "schedule") -> dict[str, Any]:
    """Refresh one chain source. Never raises. Reports to the live activity panel."""
    from pricewatch.promos.activity import activity

    adapter = get_adapter(slug)
    if not isinstance(adapter, ChainAdapter):
        return {"error": f"no chain adapter '{slug}'"}
    activity.source_started(slug, adapter.spec.name, trigger)
    result: dict[str, Any] = {"error": "interrupted"}
    try:
        result = await _run_chain_source(slug, adapter, trigger)
        return result
    finally:
        activity.source_finished(slug, result)


def chain_run_status(degraded: bool, errors: list[str], got_any: bool) -> RunStatus:
    """Return the outcome of a promotions run from what it collected."""
    if errors and not got_any:
        blocked = any("block" in e.lower() for e in errors)
        return RunStatus.BLOCKED if blocked else RunStatus.ERROR
    if degraded or errors or not got_any:
        return RunStatus.DEGRADED
    return RunStatus.OK


def _record_chain_run(
    run: ScrapeRun,
    status: RunStatus,
    promo_stats: dict[str, int],
    brochure_stats: dict[str, int],
    requests_made: int,
    errors: list[str],
) -> None:
    """Fill in the finished promotions run's outcome and counts."""
    run.finished_at = utcnow()
    run.status = status.value
    run.items_found = promo_stats["found"] + brochure_stats["found"]
    run.items_new = promo_stats["new"] + brochure_stats["new"]
    run.items_changed = promo_stats["changed"]
    run.requests_made = requests_made
    run.errors = errors[:20]
    run.notes = (
        f"{promo_stats['found']} promotions, {brochure_stats['found']} brochures, "
        f"{promo_stats['retired']} retired"
    )


async def _run_chain_source(slug: str, adapter: ChainAdapter, trigger: str) -> dict[str, Any]:
    from pricewatch.tasks.runner import _apply_rate_limit, _write_lock, get_source, sync_sources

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
        run_id, source_id = run.id, source.id
        tier, ttl = source.default_tier, source.cache_ttl_seconds

    adapter.degraded = False
    before = adapter.fetcher.requests_made
    try:
        with adapter.fetch_config(tier, ttl):
            promos, brochures, errors, promos_ok, brochures_ok = await asyncio.wait_for(
                collect(adapter), RUN_TIMEOUT_SECONDS
            )
    except TimeoutError:
        promos, brochures, promos_ok, brochures_ok = [], [], False, False
        errors = [f"timed out after {RUN_TIMEOUT_SECONDS:.0f}s"]
    requests_made = adapter.fetcher.requests_made - before

    async with _write_lock, session_scope() as session:
        source = await session.get(Source, source_id)
        run = await session.get(ScrapeRun, run_id)
        # Only retire unseen rows after a clean, non-empty pass: an empty or
        # failed fetch must not wipe the week's offers.
        promo_stats = await ingest_promotions(
            session, source, promos, complete=promos_ok and bool(promos) and not adapter.degraded
        )
        brochure_stats = await ingest_brochures(
            session, source, brochures, complete=brochures_ok and bool(brochures)
        )

        status = chain_run_status(adapter.degraded, errors, bool(promos or brochures))
        _record_chain_run(run, status, promo_stats, brochure_stats, requests_made, errors)

        source.last_run_at = utcnow()
        source.last_status = status.value
        if status in (RunStatus.BLOCKED, RunStatus.ERROR):
            source.consecutive_blocks += 1
            if source.consecutive_blocks >= settings.block_cooldown_threshold:
                source.cooldown_until = utcnow() + timedelta(hours=settings.block_cooldown_hours)
        else:
            source.consecutive_blocks = 0
            source.cooldown_until = None
        source.needs_attention = status is RunStatus.DEGRADED
        await session.flush()
        from pricewatch.tasks.health import check_source_health

        await check_source_health(session, source)

    result = {
        "source": slug,
        "status": status.value,
        "promotions": promo_stats,
        "brochures": brochure_stats,
        "requests": requests_made,
        "errors": errors,
    }
    logger.info("run_chain_source {}: {}", slug, result)
    return result


async def chain_slugs(session: AsyncSession, *, enabled_only: bool = True) -> list[str]:
    from pricewatch.core.enums import SourceKind

    stmt = sa.select(Source.slug).where(Source.kind == SourceKind.CHAIN.value)
    if enabled_only:
        stmt = stmt.where(Source.enabled.is_(True))
    return list((await session.execute(stmt)).scalars())


_refresh_task: asyncio.Task | None = None
_brochure_task: asyncio.Task | None = None


def refresh_running() -> bool:
    return _refresh_task is not None and not _refresh_task.done()


async def refresh_all(slugs: list[str], *, concurrency: int = 4) -> list[dict[str, Any]]:
    from pricewatch.promos.activity import activity

    gate = asyncio.Semaphore(concurrency)
    names = {s: a.spec.name for s in slugs if isinstance(a := get_adapter(s), ChainAdapter)}
    activity.refresh_started(slugs, names)

    async def one(slug: str) -> dict[str, Any]:
        async with gate:
            return await run_chain_source(slug, trigger="manual")

    try:
        return list(await asyncio.gather(*(one(s) for s in slugs)))
    finally:
        activity.refresh_finished()
        _start_brochure_reading()


def _start_brochure_reading() -> None:
    """Read the brochures this refresh found now rather than at the next
    scheduled sweep. Runs on its own so the Refresh button frees up while the
    model works through pages; the activity panel follows it."""
    global _brochure_task
    if _brochure_task is not None and not _brochure_task.done():
        return
    from pricewatch.promos.brochure_extract import extract_pending

    _brochure_task = asyncio.create_task(extract_pending())


def start_refresh(slugs: list[str]) -> bool:
    """Kick off a background refresh; False if one is already running."""
    global _refresh_task
    if refresh_running():
        return False
    _refresh_task = asyncio.create_task(refresh_all(slugs))
    return True
