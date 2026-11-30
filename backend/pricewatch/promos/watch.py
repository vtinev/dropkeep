"""Promotion watches: keywords + filters, checked on the user's schedule,
delivered as one grouped Telegram message per check.

Criteria live in `Watch.criteria` (no extra columns):
    {"keywords": ["кафе", "parkside"], "exclude": ["кафеварка"],
     "chains": ["lidl"], "categories": ["diy"], "skip_suspicious": false,
     "min_discount": 20, "max_price_eur": 50, "hide_card_only": false,
     "only_new": true,
     "schedule": {"mode": "daily" | "weekly" | "interval",
                  "times": ["08:00", "18:00"], "days": [0, 3]}}
For "interval", `Watch.check_interval_minutes` is the period.
"""

from __future__ import annotations

import asyncio
import re
from datetime import timedelta
from typing import Any, Literal

import sqlalchemy as sa
from loguru import logger
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from pricewatch.config import settings
from pricewatch.core.db import session_scope
from pricewatch.core.enums import NotificationStatus, PromoCategory, SourceKind
from pricewatch.core.models import Notification, Promotion, PromotionAlert, Source, Watch, utcnow
from pricewatch.promos import history, service
from pricewatch.promos.chains import CHAINS, chain_name
from pricewatch.promos.query import any_keyword, base_conditions, none_of, primary_sources

# Price-history verdicts that mean "this discount is not what it claims".
SUSPICIOUS = {"inflated", "worse"}
INSIGHT_ICONS = {"best": "✅", "same": "🔁", "worse": "⚠️", "inflated": "⚠️"}
MESSAGE_ITEMS = 20
MESSAGE_BUDGET = 3800  # Telegram caps a message at 4096 characters
STALE_AFTER = timedelta(hours=3)
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class PromoSchedule(BaseModel):
    mode: Literal["daily", "weekly", "interval"] = "daily"
    times: list[str] = Field(default_factory=lambda: ["08:00"], max_length=6)
    days: list[int] = Field(default_factory=lambda: list(range(7)), max_length=7)

    @field_validator("times")
    @classmethod
    def _times(cls, value: list[str]) -> list[str]:
        cleaned = sorted({t.strip() for t in value if t.strip()})
        for t in cleaned:
            if not _TIME.match(t):
                raise ValueError(f"time '{t}' must be HH:MM (24h)")
        return cleaned

    @field_validator("days")
    @classmethod
    def _days(cls, value: list[int]) -> list[int]:
        if any(d < 0 or d > 6 for d in value):
            raise ValueError("days are 0 (Mon) to 6 (Sun)")
        return sorted(set(value))

    @model_validator(mode="after")
    def _needs_times(self) -> PromoSchedule:
        if self.mode != "interval" and not self.times:
            raise ValueError("pick at least one time")
        if self.mode == "weekly" and not self.days:
            raise ValueError("pick at least one day")
        return self


class PromoCriteria(BaseModel):
    keywords: list[str] = Field(default_factory=list, max_length=20)
    exclude: list[str] = Field(default_factory=list, max_length=20)
    chains: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    min_discount: float | None = Field(default=None, ge=0, le=99)
    max_price_eur: float | None = Field(default=None, ge=0)
    hide_card_only: bool = False
    skip_suspicious: bool = False
    only_new: bool = True
    schedule: PromoSchedule = Field(default_factory=PromoSchedule)

    @field_validator("keywords", "exclude")
    @classmethod
    def _keywords(cls, value: list[str]) -> list[str]:
        out: list[str] = []
        for kw in value:
            kw = kw.strip()[:80]
            if kw and kw.lower() not in {k.lower() for k in out}:
                out.append(kw)
        return out

    @field_validator("chains")
    @classmethod
    def _chains(cls, value: list[str]) -> list[str]:
        return [c for c in dict.fromkeys(value) if c in CHAINS]

    @field_validator("categories")
    @classmethod
    def _categories(cls, value: list[str]) -> list[str]:
        valid = {c.value for c in PromoCategory}
        return [c for c in dict.fromkeys(value) if c in valid]

    @model_validator(mode="after")
    def _something_to_match(self) -> PromoCriteria:
        # "-кафеварка" typed as a keyword means "leave these out".
        moved = [k.lstrip("-").strip() for k in self.keywords if k.startswith("-")]
        if moved:
            self.keywords = [k for k in self.keywords if not k.startswith("-")]
            known = {e.lower() for e in self.exclude}
            self.exclude = self.exclude + [m for m in moved if m and m.lower() not in known]
        if not (self.keywords or self.chains or self.categories):
            raise ValueError("add a keyword, a store or a category")
        return self


def criteria_of(watch: Watch) -> PromoCriteria:
    return PromoCriteria.model_validate(watch.criteria or {})


def default_name(criteria: PromoCriteria) -> str:
    if criteria.keywords:
        return ", ".join(criteria.keywords)[:120]
    bits = [chain_name(c) for c in criteria.chains[:3]] + criteria.categories[:3]
    return ("Offers: " + ", ".join(bits))[:120]


def triggers(watch: Watch) -> list[Any]:
    """APScheduler triggers for this watch (one per time of day)."""
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger

    sched = criteria_of(watch).schedule
    if sched.mode == "interval":
        return [
            IntervalTrigger(
                minutes=max(60, watch.check_interval_minutes), timezone=settings.timezone
            )
        ]
    days = ",".join(str(d) for d in sched.days) if sched.mode == "weekly" else "*"
    out = []
    for t in sched.times:
        hour, minute = (int(x) for x in t.split(":"))
        out.append(
            CronTrigger(day_of_week=days, hour=hour, minute=minute, timezone=settings.timezone)
        )
    return out


# ---------------------------------------------------------------- matching
async def match(
    session: AsyncSession, criteria: PromoCriteria, *, limit: int = 200
) -> tuple[int, list[Promotion]]:
    conditions = base_conditions("now")
    primary = await primary_sources(session)
    if primary is not None:
        conditions.append(primary)
    if (kw := any_keyword(criteria.keywords)) is not None:
        conditions.append(kw)
    if criteria.chains:
        conditions.append(Promotion.chain.in_(criteria.chains))
    if criteria.categories:
        conditions.append(Promotion.category.in_(criteria.categories))
    if criteria.min_discount:
        conditions.append(Promotion.discount_pct >= criteria.min_discount)
    if criteria.max_price_eur is not None:
        conditions.append(Promotion.price_eur <= criteria.max_price_eur)
    if criteria.hide_card_only:
        conditions.append(Promotion.loyalty.is_(None))
    conditions.extend(none_of(criteria.exclude))
    total = (
        await session.execute(sa.select(sa.func.count()).select_from(Promotion).where(*conditions))
    ).scalar_one()
    rows = list(
        (
            await session.execute(
                sa.select(Promotion)
                .where(*conditions)
                .order_by(
                    Promotion.discount_pct.desc().nulls_last(),
                    Promotion.price_eur.asc().nulls_last(),
                    Promotion.id,
                )
                .limit(limit)
            )
        ).scalars()
    )
    if criteria.skip_suspicious and rows:
        verdicts = await history.insights(session, rows, service.today())
        kept = [p for p in rows if verdicts.get(p.id, {}).get("kind") not in SUSPICIOUS]
        total -= len(rows) - len(kept)
        rows = kept
    return total, rows


def alert_key(promotion: Promotion) -> str:
    # The same product re-promoted next week is news again.
    return f"{promotion.external_id}:{promotion.valid_to or ''}"[:300]


def item_payload(p: Promotion, insight: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "insight": {"kind": insight["kind"], "label": insight["label"]} if insight else None,
        "title": p.title,
        "chain": chain_name(p.chain),
        "url": p.url,
        "price_eur": p.price_eur,
        "old_price_eur": p.old_price_eur,
        "discount_pct": p.discount_pct,
        "unit": p.unit,
        "loyalty": p.loyalty,
        "valid_to": p.valid_to.isoformat() if p.valid_to else None,
    }


# ---------------------------------------------------------------- running
async def _refresh_stale_sources(criteria: PromoCriteria) -> None:
    """Make sure the stores this watch covers were checked recently, so a
    08:00 message reflects this morning's offers rather than last night's."""
    from pricewatch.adapters._promo import ChainAdapter
    from pricewatch.adapters.base import all_adapters

    wanted = set(criteria.chains)
    cutoff = utcnow() - STALE_AFTER
    async with session_scope() as session:
        rows = (
            await session.execute(
                sa.select(Source.slug, Source.last_run_at).where(
                    Source.kind == SourceKind.CHAIN.value, Source.enabled.is_(True)
                )
            )
        ).all()
    adapters = all_adapters()
    stale = []
    for slug, last_run in rows:
        adapter = adapters.get(slug)
        if not isinstance(adapter, ChainAdapter):
            continue
        if wanted and not wanted.intersection(adapter.chains):
            continue
        if last_run is None or last_run.replace(tzinfo=cutoff.tzinfo) < cutoff:
            stale.append(slug)
    if stale:
        logger.info("Promotion watch: refreshing stale stores {}", stale)
        gate = asyncio.Semaphore(4)

        async def one(slug: str) -> None:
            async with gate:
                await service.run_chain_source(slug, trigger="watch")

        await asyncio.gather(*(one(s) for s in stale))


async def run_promotion_watch(
    watch_id: int, *, manual: bool = False, refresh: bool = True
) -> dict[str, Any]:
    """One scheduled check. `manual` (Run now) re-sends current matches even
    if they were reported before, so the user can see what the message is like."""
    async with session_scope() as session:
        watch = await session.get(Watch, watch_id)
        if watch is None or (not watch.enabled and not manual):
            return {"skipped": "missing or disabled"}
        criteria = criteria_of(watch)

    if refresh:
        await _refresh_stale_sources(criteria)

    from pricewatch.tasks.runner import _write_lock

    async with _write_lock, session_scope() as session:
        watch = await session.get(Watch, watch_id)
        if watch is None:
            return {"skipped": "deleted"}
        watch.last_checked_at = utcnow()
        total, rows = await match(session, criteria)
        seen = set(
            (
                await session.execute(
                    sa.select(PromotionAlert.promotion_key).where(
                        PromotionAlert.watch_id == watch_id,
                        PromotionAlert.promotion_key.in_({alert_key(p) for p in rows}),
                    )
                )
            ).scalars()
        )
        fresh = [p for p in rows if alert_key(p) not in seen]
        report = rows if (manual or not criteria.only_new) else fresh
        if not report:
            return {"watch_id": watch_id, "matches": total, "new": 0, "sent": False}
        verdicts = await history.insights(session, report[:MESSAGE_ITEMS], service.today())

        for p in fresh:
            session.add(
                PromotionAlert(watch_id=watch_id, promotion_key=alert_key(p), valid_to=p.valid_to)
            )
        now = utcnow()
        notification = Notification(
            watch_id=watch_id,
            event="promotions",
            dedup_key=f"promo:{watch_id}:{now.isoformat()}",
            payload={
                "watch_name": watch.name,
                "reason": {"type": "promotion", "criteria": watch.criteria},
                "total": total,
                "new": len(fresh),
                "shown": len(report),
                "only_new": criteria.only_new and not manual,
                "items": [item_payload(p, verdicts.get(p.id)) for p in report[:MESSAGE_ITEMS]],
            },
            status=NotificationStatus.PENDING.value,
        )
        session.add(notification)
        watch.last_triggered_at = now
        await session.flush()

        # The user chose this time, so deliver now rather than waiting for the
        # outbox (which also holds messages back during quiet hours).
        sent = False
        if watch.is_muted and not manual:
            notification.status = NotificationStatus.SUPPRESSED.value
        else:
            sent = await deliver(session, notification)
        return {"watch_id": watch_id, "matches": total, "new": len(fresh), "sent": sent}


async def deliver(session: AsyncSession, notification: Notification) -> bool:
    from pricewatch.notify.telegram import _keyboard, format_notification, send_message

    text, image = await format_notification(session, notification)
    notification.attempts += 1
    if await send_message(
        session, text, image=image, keyboard=_keyboard({}, notification.watch_id)
    ):
        notification.status = NotificationStatus.SENT.value
        notification.sent_at = utcnow()
        return True
    notification.error = "send failed (is Telegram paired?)"
    return False  # stays pending; the outbox retries it


def format_promotions(payload: dict[str, Any]) -> str:  # noqa: PLR0915 - legacy, see CONTRIBUTING
    """Telegram HTML for one grouped promotions message: a header, then the
    offers under a heading per store. Items are added while they fit, so the
    HTML is never cut mid-tag."""
    from pricewatch.core.currency import format_money
    from pricewatch.notify.telegram import _esc, _link, _short

    items = payload.get("items") or []
    shown = payload.get("shown", len(items))
    total = payload.get("total", shown)
    head = f"🏷 <b>{_esc(payload.get('watch_name') or 'Promotions')}</b>"
    if payload.get("only_new"):
        head += f"  ·  {shown} new offer{'s' if shown != 1 else ''}"
    else:
        head += f"  ·  {total} current offer{'s' if total != 1 else ''}"

    # Keep the relevance order of stores as they first appear.
    by_store: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        by_store.setdefault(item.get("chain") or "Other", []).append(item)

    lines = [head]
    used = len(head)
    included = 0
    full = False
    for store, store_items in by_store.items():
        heading = f"\n<b>{_esc(store)}</b>"
        if used + len(heading) + 120 > MESSAGE_BUDGET:
            break
        lines.append(heading)
        used += len(heading) + 1
        for item in store_items:
            title = _link(item.get("url"), _esc(_short(item.get("title") or "", 90)))
            price = (
                f"<b>{format_money(item['price_eur'])}</b>"
                if item.get("price_eur") is not None
                else "<i>price in brochure</i>"
            )
            if item.get("unit"):
                price += f" /{_esc(item['unit'])}"
            if item.get("old_price_eur"):
                price += f"  <s>{format_money(item['old_price_eur'])}</s>"
            if item.get("discount_pct"):
                price += f"  <b>−{round(item['discount_pct'])}%</b>"
            if item.get("valid_to"):
                _, month, day = item["valid_to"].split("-")
                price += f"  ·  until {day}.{month}"
            line = f"• {title}\n   {price}"
            notes = []
            if item.get("loyalty"):
                notes.append(f"💳 {_esc(item['loyalty'])}")
            if insight := item.get("insight"):
                icon = INSIGHT_ICONS.get(insight.get("kind"), "ℹ️")
                notes.append(f"{icon} {_esc(insight.get('label') or '')}")
            if notes:
                line += "\n   " + "  ·  ".join(notes)
            if used + len(line) > MESSAGE_BUDGET:
                full = True
                break
            lines.append(line)
            used += len(line) + 1
            included += 1
        if full:
            break
    if shown > included:
        lines.append(f"\n<i>…and {shown - included} more on the Promotions page.</i>")
    return "\n".join(lines)
