"""Tell the owner when a source stops working, and when it recovers.

Sites change their markup without notice. A broken store adapter does not
crash; it quietly returns nothing, so the Promotions page just looks thinner.
After each run we look at the last few runs and send one Telegram message when
a source has failed twice in a row, and one when it works again.
"""

from __future__ import annotations

from statistics import median

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from dropkeep.core.enums import NotificationStatus, RunStatus, SourceKind
from dropkeep.core.models import Notification, ScrapeRun, Source, utcnow

FAILING = {RunStatus.ERROR.value, RunStatus.BLOCKED.value}
STREAK = 2  # one bad run is often a hiccup; two in a row is a pattern
COLLAPSE = 0.3  # under 30% of the usual item count
MIN_BASELINE = 20


def _problem(source: Source, run: ScrapeRun, usual: float | None) -> str | None:
    """Why this run counts as failed, or None if it looks fine."""
    if run.status in FAILING:
        reason = (run.errors or ["unknown error"])[0]
        return str(reason)[:200]
    # A degraded run that found nothing got a page without the expected markup, such
    # as an anti-bot page served with HTTP 200: a failure, whatever kind of source.
    if run.status == RunStatus.DEGRADED.value and run.items_found == 0:
        return "returned a page without its product list"
    # Store chains always have offers; zero or a collapse means the scraper broke.
    # Other sources legitimately find nothing for some searches.
    if source.kind != SourceKind.CHAIN.value:
        return None
    if run.items_found == 0:
        return "returned no offers"
    if usual and usual >= MIN_BASELINE and run.items_found < usual * COLLAPSE:
        return f"returned only {run.items_found} items (usually about {round(usual)})"
    return None


def _when(run: ScrapeRun) -> str:
    return run.started_at.strftime("%d.%m %H:%M UTC")


async def check_source_health(session: AsyncSession, source: Source) -> str | None:
    """Queue a "broken" or "working again" message if the state changed.
    Returns "broken", "recovered" or None. Call after the run is finished."""
    from dropkeep.notify.telegram import _esc

    runs = list(
        (
            await session.execute(
                sa.select(ScrapeRun)
                .where(
                    ScrapeRun.source_id == source.id,
                    ScrapeRun.status != RunStatus.RUNNING.value,
                )
                .order_by(ScrapeRun.started_at.desc(), ScrapeRun.id.desc())
                .limit(8)
            )
        ).scalars()
    )
    if not runs:
        return None
    good_counts = [r.items_found for r in runs[1:] if r.status not in FAILING and r.items_found > 0]
    usual = median(good_counts) if good_counts else None
    problems = [_problem(source, r, usual) for r in runs]

    streak = 0
    for problem in problems:
        if problem is None:
            break
        streak += 1

    config = dict(source.config or {})
    alerted = config.get("health_alert")
    if streak >= STREAK and not alerted:
        last_good = next((r for r, p in zip(runs, problems, strict=True) if p is None), None)
        since = f"\nLast good run: {_when(last_good)}." if last_good else ""
        text = (
            f"⚠️ <b>{_esc(source.name)}</b> looks broken: {_esc(problems[0] or '')} "
            f"({streak} runs in a row).{since}\n"
            "The site may have changed; its offers may be missing until it is fixed."
        )
        state = "broken"
        config["health_alert"] = utcnow().isoformat(timespec="seconds")
    elif streak == 0 and alerted:
        text = f"✅ <b>{_esc(source.name)}</b> is working again ({runs[0].items_found} items)."
        state = "recovered"
        config.pop("health_alert", None)
    else:
        return None

    source.config = config  # reassign so the JSON change is saved
    session.add(
        Notification(
            watch_id=None,
            event="source_health",
            dedup_key=f"health:{source.slug}:{state}:{utcnow().isoformat(timespec='seconds')}",
            payload={"text": text, "source": source.slug, "state": state},
            status=NotificationStatus.PENDING.value,
        )
    )
    return state
