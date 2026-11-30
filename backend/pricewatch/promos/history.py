"""Promotion price history: is this "−40%" really a good deal?

Chains publish a "was" price next to each offer, but nothing stops it from
being inflated, and the same "deal" often comes back every few weeks. We keep
each product's promoted prices over time and compare the current offer with
what the chain asked before.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from pricewatch.core.currency import format_money
from pricewatch.core.models import PromoPriceHistory, Promotion

LOOKBACK = timedelta(days=180)
KEEP = timedelta(days=400)
_CHUNK = 500
_TOLERANCE = 0.01  # 1%: rounding noise between weeks is not a price change


def product_key(normalized_title: str, loyalty: str | None) -> str:
    return (normalized_title + (" #card" if loyalty else ""))[:520]


@dataclass(frozen=True)
class Seen:
    chain: str
    key: str
    price_eur: float | None
    old_price_eur: float | None


async def _history(
    session: AsyncSession, keys: set[tuple[str, str]], since: date | None = None
) -> dict[tuple[str, str], list[PromoPriceHistory]]:
    """History rows per (chain, product_key), oldest first."""
    out: dict[tuple[str, str], list[PromoPriceHistory]] = defaultdict(list)
    by_chain: dict[str, list[str]] = defaultdict(list)
    for chain, key in keys:
        by_chain[chain].append(key)
    for chain, chain_keys in by_chain.items():
        for i in range(0, len(chain_keys), _CHUNK):
            stmt = sa.select(PromoPriceHistory).where(
                PromoPriceHistory.chain == chain,
                PromoPriceHistory.product_key.in_(chain_keys[i : i + _CHUNK]),
            )
            if since is not None:
                stmt = stmt.where(PromoPriceHistory.last_seen >= since)
            stmt = stmt.order_by(PromoPriceHistory.last_seen, PromoPriceHistory.id)
            for row in (await session.execute(stmt)).scalars():
                out[(chain, row.product_key)].append(row)
    return out


def _same(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= max(a, b) * _TOLERANCE


async def record(session: AsyncSession, seen: list[Seen], day: date) -> int:
    """Extend the current price spell of each product, or start a new one when
    the price changed. Returns the number of new spells.

    Several products can share one title (sizes, colours, "Блуза" at three
    prices). Their history would flip between prices every run and produce
    nonsense verdicts, so a title seen at different prices in one run is skipped."""
    groups: dict[tuple[str, str], list[Seen]] = defaultdict(list)
    for item in seen:
        if item.price_eur is not None and item.key:
            groups[(item.chain, item.key)].append(item)
    unique = {
        chain_key: items[0]
        for chain_key, items in groups.items()
        if all(
            _same(other.price_eur, items[0].price_eur)
            and _same(other.old_price_eur, items[0].old_price_eur)
            for other in items[1:]
        )
    }
    if not unique:
        return 0
    history = await _history(session, set(unique), since=day - LOOKBACK)
    started = 0
    for ck, s in unique.items():
        rows = history.get(ck)
        row = rows[-1] if rows else None
        if (
            row is not None
            and _same(row.price_eur, s.price_eur)
            and _same(row.old_price_eur, s.old_price_eur)
        ):
            if row.last_seen < day:
                row.last_seen = day
            continue
        session.add(
            PromoPriceHistory(
                chain=s.chain,
                product_key=s.key,
                price_eur=s.price_eur,
                old_price_eur=s.old_price_eur,
                first_seen=day,
                last_seen=day,
            )
        )
        started += 1
    return started


def _weeks(days: int) -> str:
    weeks = max(1, round(days / 7))
    return f"{weeks} week{'s' if weeks != 1 else ''}"


def judge(
    price: float | None,
    old: float | None,
    started: date,
    today: date,
    history: list[PromoPriceHistory],
) -> dict[str, Any] | None:
    """Compare one offer with the product's earlier price spells (pure)."""
    if price is None:
        return None
    past = [h for h in history if h.last_seen < started]
    if not past:
        return None
    lowest = min(past, key=lambda h: (h.price_eur, -h.last_seen.toordinal()))
    span = (today - min(h.first_seen for h in past)).days
    when = lowest.last_seen.strftime("%d.%m")
    past_olds = [h.old_price_eur for h in past if h.old_price_eur]
    base = {"lowest_eur": lowest.price_eur, "lowest_on": lowest.last_seen.isoformat()}

    if (
        old
        and past_olds
        and old > max(past_olds) * 1.05
        and price >= lowest.price_eur * (1 - _TOLERANCE)
    ):
        return {
            "kind": "inflated",
            "label": f"“Was” price raised from {format_money(max(past_olds))}",
            **base,
        }
    if price > lowest.price_eur * (1 + _TOLERANCE):
        return {"kind": "worse", "label": f"Was {format_money(lowest.price_eur)} on {when}", **base}
    if price < lowest.price_eur * (1 - _TOLERANCE):
        return {"kind": "best", "label": f"Lowest price in {_weeks(span)}", **base}
    if (started - lowest.last_seen).days < 7:
        return None  # the same offer simply carried on; nothing to say
    return {"kind": "same", "label": f"Same price on {when}", **base}


async def insights(
    session: AsyncSession, promotions: list[Promotion], today: date
) -> dict[int, dict[str, Any]]:
    """Insight per promotion id, for the ones with earlier history."""
    keyed = {
        p.id: (p.chain, product_key(p.normalized_title, p.loyalty))
        for p in promotions
        if p.price_eur is not None and p.normalized_title
    }
    if not keyed:
        return {}
    history = await _history(session, set(keyed.values()), since=today - LOOKBACK)
    out: dict[int, dict[str, Any]] = {}
    for promo in promotions:
        rows = history.get(keyed.get(promo.id))  # type: ignore[arg-type]
        if not rows:
            continue
        started = promo.valid_from or promo.first_seen_at.date()
        verdict = judge(promo.price_eur, promo.old_price_eur, started, today, rows)
        if verdict:
            out[promo.id] = verdict
    return out


async def prune(session: AsyncSession, today: date) -> int:
    result = await session.execute(
        sa.delete(PromoPriceHistory).where(PromoPriceHistory.last_seen < today - KEEP)
    )
    return result.rowcount or 0
