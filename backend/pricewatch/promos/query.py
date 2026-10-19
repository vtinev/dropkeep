"""Shared promotion filters for the Promotions page and promotion watches."""

from __future__ import annotations

from datetime import timedelta
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from pricewatch.adapters._promo import ChainAdapter
from pricewatch.adapters.base import all_adapters
from pricewatch.core.models import Brochure, Promotion, Source, utcnow
from pricewatch.core.text import normalize
from pricewatch.promos import service

When = Literal["now", "upcoming", "all"]

# Undated items cannot expire on their own, so they need fresher evidence:
# the store must still list them, and they must not have started long ago.
UNDATED_SEEN_WITHIN = timedelta(days=3)
UNDATED_MAX_AGE = timedelta(days=60)


def _not_stale(model: type[Promotion] | type[Brochure]) -> list[sa.ColumnElement[bool]]:
    """Never show expired or abandoned promotions/brochures."""
    today = service.today()
    seen_since = (utcnow() - UNDATED_SEEN_WITHIN).replace(tzinfo=None)  # stored as naive UTC
    return [
        model.is_active.is_(True),
        sa.or_(model.valid_to.is_(None), model.valid_to >= today),
        sa.or_(
            model.valid_to.is_not(None),
            sa.and_(
                model.last_seen_at >= seen_since,
                sa.or_(model.valid_from.is_(None), model.valid_from >= today - UNDATED_MAX_AGE),
            ),
        ),
    ]


def brochure_conditions(when: When = "all") -> list[sa.ColumnElement[bool]]:
    today = service.today()
    conditions = _not_stale(Brochure)
    if when == "now":
        conditions.append(sa.or_(Brochure.valid_from.is_(None), Brochure.valid_from <= today))
    elif when == "upcoming":
        conditions.append(Brochure.valid_from > today)
    return conditions


def adapter_breadth() -> dict[str, int]:
    """How many chains each chain adapter covers, keyed by source slug.
    A direct adapter (1 chain) beats an aggregator for the same chain."""
    return {
        slug: len(adapter.chains) or 99
        for slug, adapter in all_adapters().items()
        if isinstance(adapter, ChainAdapter)
    }


async def primary_sources(session: AsyncSession) -> sa.ColumnElement[bool] | None:
    """Per chain, keep promotions from the most specific source only, so an
    aggregator never duplicates a chain that has its own adapter."""
    breadth = adapter_breadth()
    rows = (
        await session.execute(
            sa.select(Promotion.chain, Promotion.source_id, Source.slug)
            .join(Source, Source.id == Promotion.source_id)
            .where(Promotion.is_active.is_(True))
            .distinct()
        )
    ).all()
    best: dict[str, tuple[int, int]] = {}
    for chain, source_id, slug in rows:
        rank = breadth.get(slug, 99)
        if chain not in best or rank < best[chain][0]:
            best[chain] = (rank, source_id)
    if not best:
        return None
    return sa.or_(
        *[
            sa.and_(Promotion.chain == chain, Promotion.source_id == source_id)
            for chain, (_, source_id) in best.items()
        ]
    )


def base_conditions(when: When) -> list[sa.ColumnElement[bool]]:
    today = service.today()
    conditions = _not_stale(Promotion)
    if when == "now":
        conditions.append(sa.or_(Promotion.valid_from.is_(None), Promotion.valid_from <= today))
    elif when == "upcoming":
        conditions.append(Promotion.valid_from > today)
    return conditions


def text_conditions(q: str | None) -> list[sa.ColumnElement[bool]]:
    """Every word of `q` must appear in the title."""
    words = normalize(q, drop_stopwords=False).split() if q else []
    return [Promotion.normalized_title.contains(word) for word in words[:6]]


def any_keyword(keywords: list[str]) -> sa.ColumnElement[bool] | None:
    """Any keyword matches; within one keyword every word must appear."""
    clauses = [sa.and_(*conds) for kw in keywords if (conds := text_conditions(kw))]
    return sa.or_(*clauses) if clauses else None
