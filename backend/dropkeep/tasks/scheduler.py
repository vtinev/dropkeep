"""In-process scheduler.

APScheduler rather than Celery + Redis: this is a single-user deployment where
the operational cost of extra services outweighs the benefit of a distributed
queue. Job definitions live in the database, so schedules are editable from the
UI and survive restarts.
"""

from __future__ import annotations

import asyncio
from typing import Any

import sqlalchemy as sa
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from loguru import logger

from dropkeep.config import settings
from dropkeep.core.db import session_scope
from dropkeep.core.enums import WatchType
from dropkeep.core.models import Watch, utcnow
from dropkeep.notify.digest import send_digest
from dropkeep.notify.telegram import flush_outbox
from dropkeep.tasks.runner import (
    housekeeping,
    run_watch,
    sync_sources,
)

# Cron jobs (digest, housekeeping) are wall-clock times in the user's zone.
scheduler = AsyncIOScheduler(
    timezone=settings.timezone,
    job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 600},
)

WATCH_JOB_PREFIX = "watch:"
SOURCE_JOB_PREFIX = "source:"


async def _guard(name: str, coro_factory) -> Any:
    """A failing job must never kill the scheduler thread."""
    try:
        return await coro_factory()
    except Exception:  # noqa: BLE001 - isolate scheduled jobs
        logger.exception("Scheduled job '{}' failed", name)
        return None


async def _run_watch_job(watch_id: int) -> None:
    await _guard(f"watch {watch_id}", lambda: run_watch(watch_id))


async def _run_source_job(source_id: int) -> None:
    from dropkeep.core.models import Source
    from dropkeep.tasks.runner import run_source

    async with session_scope() as session:
        source = await session.get(Source, source_id)
        slug = source.slug if source and source.enabled else None
    if slug:
        await _guard(
            f"source {slug}", lambda: run_source(slug, trigger="schedule", use_search=False)
        )


async def _flush_job() -> None:
    async def telegram_work():
        async with session_scope() as session:
            sent = await flush_outbox(session)
            if sent:
                logger.info("Sent {} Telegram notifications", sent)

    async def push_work():
        from dropkeep.notify.push import flush_push

        async with session_scope() as session:
            await flush_push(session)

    await _guard("Telegram outbox", telegram_work)
    await _guard("browser push outbox", push_work)


async def _digest_job() -> None:
    async def work():
        async with session_scope() as session:
            await send_digest(session)

    await _guard("digest", work)


async def _housekeeping_job() -> None:
    await _guard("housekeeping", housekeeping)


async def _pack_updates_job() -> None:
    """Note which packs added from a link have changes. Applying them is up to the user."""
    from dropkeep.packs.service import check_for_updates

    async def work():
        async with session_scope() as session:
            await check_for_updates(session)

    await _guard("pack updates", work)


async def _brochure_extract_job() -> None:
    from dropkeep.promos.brochure_extract import extract_pending

    await _guard("brochure extraction", extract_pending)


async def sync_watch_jobs_if_running() -> None:
    """Apply watch schedule changes when the scheduler runs in this process."""
    if scheduler.running:
        try:
            await sync_watch_jobs()
        except Exception:  # noqa: BLE001 - preserve a committed watch if scheduling fails
            logger.exception("Could not reschedule watch jobs")


async def sync_watch_jobs() -> int:
    """Reconcile scheduler jobs with the watches table.

    Called at startup and whenever a watch is created or edited, so schedule
    changes take effect without a restart.
    """
    async with session_scope() as session:
        watches = list(
            (await session.execute(sa.select(Watch).where(Watch.enabled.is_(True)))).scalars()
        )
        # job id -> (watch id, trigger, run immediately on creation)
        wanted: dict[str, tuple[int, Any, bool]] = {}
        for w in watches:
            if w.type == WatchType.PROMOTION.value:
                from dropkeep.promos.watch import triggers

                try:
                    promo_triggers = triggers(w)
                except Exception:  # noqa: BLE001 - isolate scheduled jobs
                    logger.exception("Promotion watch {} has an invalid schedule", w.id)
                    continue
                # Promotion watches fire at the user's chosen times only.
                for i, trigger in enumerate(promo_triggers):
                    suffix = f":{i}" if i else ""
                    wanted[f"{WATCH_JOB_PREFIX}{w.id}{suffix}"] = (w.id, trigger, False)
                continue
            minutes = max(10, w.check_interval_minutes)
            wanted[f"{WATCH_JOB_PREFIX}{w.id}"] = (
                w.id,
                IntervalTrigger(minutes=minutes, jitter=int(minutes * 6)),
                True,
            )

    for job in list(scheduler.get_jobs()):
        if job.id.startswith(WATCH_JOB_PREFIX) and job.id not in wanted:
            job.remove()

    for job_id, (watch_id, trigger, immediate) in wanted.items():
        existing = scheduler.get_job(job_id)
        if existing is None:
            extra = {"next_run_time": utcnow()} if immediate else {}
            scheduler.add_job(
                _run_watch_job,
                trigger=trigger,
                id=job_id,
                args=[watch_id],
                name=f"watch {watch_id}",
                # Stagger first runs so restarting does not fire every watch at once.
                **extra,
            )
        else:
            existing.reschedule(trigger=trigger)
    return len(wanted)


async def sync_source_jobs() -> int:
    """Reconcile enabled source crawl schedules with APScheduler."""
    from dropkeep.adapters.base import BaseAdapter, all_adapters
    from dropkeep.core.models import Source

    async with session_scope() as session:
        sources = list(
            (await session.execute(sa.select(Source).where(Source.enabled.is_(True)))).scalars()
        )
        adapters = all_adapters()
        wanted = {
            f"{SOURCE_JOB_PREFIX}{source.id}": max(10, source.schedule_minutes)
            for source in sources
            if source.slug in adapters
            and type(adapters[source.slug]).crawl is not BaseAdapter.crawl
        }

    for job in list(scheduler.get_jobs()):
        if job.id.startswith(SOURCE_JOB_PREFIX) and job.id not in wanted:
            job.remove()
    for job_id, minutes in wanted.items():
        source_id = int(job_id.removeprefix(SOURCE_JOB_PREFIX))
        trigger = IntervalTrigger(minutes=minutes, jitter=max(1, int(minutes * 0.2)))
        existing = scheduler.get_job(job_id)
        if existing is None:
            scheduler.add_job(
                _run_source_job,
                trigger=trigger,
                id=job_id,
                args=[source_id],
                name=f"source {source_id}",
            )
        else:
            existing.reschedule(trigger=trigger)
    return len(wanted)


async def _refresh_sources_job() -> None:
    async with session_scope() as session:
        await sync_sources(session)
    await sync_source_jobs()


def install_core_jobs() -> None:
    scheduler.add_job(
        _refresh_sources_job,
        IntervalTrigger(minutes=1),
        id="source_registry",
        name="refresh installed sources",
        replace_existing=True,
    )
    scheduler.add_job(
        _flush_job,
        IntervalTrigger(minutes=1),
        id="outbox",
        name="flush notification outbox",
        replace_existing=True,
    )
    scheduler.add_job(
        _digest_job,
        CronTrigger(
            hour=settings.digest_hour, minute=settings.digest_minute, timezone=settings.timezone
        ),
        id="digest",
        name="daily digest",
        replace_existing=True,
    )
    scheduler.add_job(
        _housekeeping_job,
        CronTrigger(hour=3, minute=0, timezone=settings.timezone),
        id="housekeeping",
        name="nightly housekeeping",
        replace_existing=True,
    )
    scheduler.add_job(
        _pack_updates_job,
        CronTrigger(hour=4, minute=30, timezone=settings.timezone),
        id="pack_updates",
        name="check linked source packs for updates",
        replace_existing=True,
    )
    # Reads products out of new brochure PDFs with the vision model. Runs apart
    # from the chain refresh because one brochure is minutes of model time.
    scheduler.add_job(
        _brochure_extract_job,
        IntervalTrigger(minutes=15, jitter=120),
        id="brochure_extract",
        name="brochure product extraction",
        replace_existing=True,
    )


def reschedule_runtime_jobs() -> None:
    """Apply settings edited through the API without requiring a restart."""
    if scheduler.get_job("housekeeping"):
        scheduler.reschedule_job(
            "housekeeping", trigger=CronTrigger(hour=3, minute=0, timezone=settings.timezone)
        )
    if scheduler.get_job("digest"):
        scheduler.reschedule_job(
            "digest",
            trigger=CronTrigger(
                hour=settings.digest_hour, minute=settings.digest_minute, timezone=settings.timezone
            ),
        )


async def start() -> None:
    async with session_scope() as session:
        created = await sync_sources(session)
    if created:
        logger.info("Registered {} new sources", created)

    install_core_jobs()
    count = await sync_watch_jobs()
    source_count = await sync_source_jobs()
    scheduler.start()
    logger.info("Scheduler started with {} watch jobs and {} source jobs", count, source_count)


async def shutdown() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)


async def run_forever() -> None:
    """Entry point for `dropkeep worker`."""
    await start()
    try:
        while True:
            await asyncio.sleep(3600)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await shutdown()
