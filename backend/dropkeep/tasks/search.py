"""Live search: ask sources directly and keep what they return."""

from __future__ import annotations

import asyncio
from typing import Any

import sqlalchemy as sa
from loguru import logger

from dropkeep.adapters.base import BaseAdapter, get_adapter
from dropkeep.core.db import session_scope
from dropkeep.core.enums import ListingKind, SourceKind
from dropkeep.core.models import Offer, Source, utcnow
from dropkeep.core.schemas import Filters, RawItem, SearchResult
from dropkeep.core.text import search_relevance
from dropkeep.llm.matching import match_offer
from dropkeep.scraping import pipeline
from dropkeep.tasks.runner import (
    _apply_embeddings,
    _apply_rate_limit,
    _collect,
    _prime_embeddings,
    _write_lock,
    get_source,
    spawn_background,
)
from dropkeep.watches.engine import evaluate_events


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
