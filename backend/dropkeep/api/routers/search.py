"""Federated search: streaming (SSE) and stored."""

from __future__ import annotations

import asyncio
import json
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Query
from loguru import logger
from sse_starlette.sse import EventSourceResponse

from dropkeep.api.deps import Auth, Paging, Session, csv_list, title_words
from dropkeep.core.enums import ListingKind, ListingStatus, SourceKind
from dropkeep.core.models import Listing, Offer, PricePoint, Source
from dropkeep.core.schemas import Filters, SearchResult
from dropkeep.llm.client import llm
from dropkeep.llm.extraction import parse_query
from dropkeep.tasks.runner import search_source

router = APIRouter(prefix="/search", tags=["search"], dependencies=[Auth])


def _filters(
    min_price: float | None,
    max_price: float | None,
    condition: str | None,
    kind: str | None,
    limit: int,
    max_pages: int,
) -> Filters:
    from dropkeep.core.enums import Condition

    return Filters(
        min_price_eur=min_price,
        max_price_eur=max_price,
        condition=Condition(condition) if condition else None,
        kind=ListingKind(kind) if kind else None,
        limit=limit,
        max_pages=max_pages,
    )


async def _target_slugs(session: Session, sources: str | None, kind: str | None) -> list[str]:
    stmt = sa.select(Source.slug).where(Source.enabled.is_(True))
    if sources:
        stmt = stmt.where(Source.slug.in_(csv_list(sources)))
    elif kind == ListingKind.REAL_ESTATE.value:
        stmt = stmt.where(Source.kind == SourceKind.REAL_ESTATE.value)
    else:
        stmt = stmt.where(
            Source.kind.not_in((SourceKind.REAL_ESTATE.value, SourceKind.CHAIN.value))
        )
    return list((await session.execute(stmt)).scalars())


@router.get("/stream")
async def stream_search(
    session: Session,
    q: Annotated[str, Query(min_length=1)],
    sources: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    condition: str | None = None,
    kind: str | None = None,
    limit: int = 40,
    max_pages: int = 1,
    smart: bool = True,
):
    """Server-sent events, one message per source as it finishes.

    Results stream rather than block because a slow source should not hold up
    the six that already answered.
    """

    async def publish():
        # Keep query understanding inside the generator so the browser receives
        # progress while a local model is working instead of waiting on an
        # unopened SSE connection.
        filters = _filters(min_price, max_price, condition, kind, limit, max_pages)
        query = q
        yield {
            "event": "progress",
            "data": json.dumps(
                {
                    "stage": "query",
                    "status": "active",
                    "label": "Understanding your search",
                    "detail": "Checking the query and extracting filters",
                }
            ),
        }
        method = "rules"
        if smart:
            ai_available = await llm.available()
            method = "ai" if ai_available else "rules"
            yield {
                "event": "progress",
                "data": json.dumps(
                    {
                        "stage": "query",
                        "status": "active",
                        "label": "AI is interpreting your search"
                        if ai_available
                        else "Parsing your search",
                        "detail": (
                            f"Using the local {llm.provider.replace('_', ' ')} model"
                            if ai_available
                            else "Local AI is unavailable; using deterministic filters"
                        ),
                        "method": method,
                    }
                ),
            }
            query, parsed = await parse_query(q, use_llm=ai_available)
            for field in ("min_price_eur", "max_price_eur", "condition"):
                if getattr(filters, field) is None:
                    setattr(filters, field, getattr(parsed, field))

        yield {
            "event": "progress",
            "data": json.dumps(
                {
                    "stage": "query",
                    "status": "complete",
                    "label": "Search understood",
                    "detail": f"Searching for “{query}”",
                    "method": method,
                }
            ),
        }
        slugs = await _target_slugs(session, sources, kind)
        yield {
            "event": "start",
            "data": json.dumps(
                {"sources": slugs, "query": query, "filters": filters.model_dump(mode="json")}
            ),
        }
        if not slugs:
            yield {"event": "done", "data": json.dumps({"total": 0})}
            return

        async def guarded_search(slug: str):
            try:
                return await search_source(slug, query, filters)
            except Exception as exc:  # noqa: BLE001 - continue searching other stores
                logger.exception("Search failed for {}", slug)
                # A failed adapter is one completed source, not a reason to
                # terminate the whole EventSource connection.
                return slug, [], f"{type(exc).__name__}: {exc}"

        tasks = [asyncio.create_task(guarded_search(slug)) for slug in slugs]
        total = 0
        try:
            for completed in asyncio.as_completed(tasks):
                slug, results, error = await completed
                total += len(results)
                yield {
                    "event": "results",
                    "data": json.dumps(
                        {
                            "source": slug,
                            "error": error,
                            "results": [r.model_dump(mode="json") for r in results],
                        }
                    ),
                }
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
        yield {
            "event": "progress",
            "data": json.dumps(
                {
                    "stage": "ranking",
                    "status": "complete",
                    "label": "Results combined",
                    "detail": f"Scored and sorted {total} matches from {len(slugs)} sources",
                }
            ),
        }
        yield {"event": "done", "data": json.dumps({"total": total})}

    return EventSourceResponse(publish())


@router.get("/stored", response_model=list[SearchResult])
async def search_stored(
    session: Session,
    paging: Paging,
    q: str | None = None,
    kind: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    source_id: int | None = None,
) -> list[SearchResult]:
    """Search what has already been collected - instant, no network."""
    names = {
        row.id: (row.slug, row.name)
        for row in (await session.execute(sa.select(Source.id, Source.slug, Source.name))).all()
    }
    attention = set(
        (
            await session.scalars(
                sa.select(Source.slug).where(
                    sa.or_(
                        Source.needs_attention.is_(True),
                        Source.last_status.in_(["error", "blocked", "degraded"]),
                    )
                )
            )
        ).all()
    )
    out: list[SearchResult] = []

    if kind != "offer":
        stmt = sa.select(Listing).where(Listing.status == ListingStatus.ACTIVE.value)
        if kind in (ListingKind.SECONDHAND.value, ListingKind.REAL_ESTATE.value):
            stmt = stmt.where(Listing.kind == kind)
        if (match := title_words(Listing.normalized_title, q, any_word=True)) is not None:
            stmt = stmt.where(match)
        if min_price is not None:
            stmt = stmt.where(Listing.price_eur >= min_price)
        if max_price is not None:
            stmt = stmt.where(Listing.price_eur <= max_price)
        if source_id:
            stmt = stmt.where(Listing.source_id == source_id)
        rows = (
            await session.execute(
                stmt.order_by(Listing.first_seen_at.desc())
                .limit(paging.limit)
                .offset(paging.offset)
            )
        ).scalars()
        for listing in rows:
            slug, name = names.get(listing.source_id, ("?", "?"))
            out.append(
                SearchResult(
                    kind="listing",
                    id=listing.id,
                    source_slug=slug,
                    source_name=name,
                    title=listing.title,
                    url=listing.url,
                    price=listing.price,
                    currency=listing.currency,
                    price_eur=listing.price_eur,
                    image_url=(listing.images or [None])[0],
                    condition=listing.condition,
                    location=listing.location or listing.city,
                    seller=listing.seller,
                    posted_at=listing.posted_at,
                    last_seen_at=listing.last_seen_at,
                    source_attention=slug in attention,
                )
            )

    if kind not in (ListingKind.SECONDHAND.value, ListingKind.REAL_ESTATE.value):
        landed = Offer.landed_eur
        stmt = sa.select(Offer).where(Offer.is_active.is_(True))
        if (match := title_words(Offer.normalized_title, q, any_word=True)) is not None:
            stmt = stmt.where(match)
        if min_price is not None:
            stmt = stmt.where(landed >= min_price)
        if max_price is not None:
            stmt = stmt.where(landed <= max_price)
        if source_id:
            stmt = stmt.where(Offer.source_id == source_id)
        rows = (
            await session.execute(stmt.order_by(landed).limit(paging.limit).offset(paging.offset))
        ).scalars()

        offers = list(rows)
        with_history: set[int] = set()
        if offers:
            counted = await session.execute(
                sa.select(PricePoint.offer_id, sa.func.count())
                .where(PricePoint.offer_id.in_([o.id for o in offers]))
                .group_by(PricePoint.offer_id)
                .having(sa.func.count() > 1)
            )
            with_history = {row[0] for row in counted.all()}

        for offer in offers:
            slug, name = names.get(offer.source_id, ("?", "?"))
            out.append(
                SearchResult(
                    kind="offer",
                    id=offer.id,
                    source_slug=slug,
                    source_name=name,
                    title=offer.title,
                    url=offer.url,
                    price=offer.current_price,
                    currency=offer.currency,
                    price_eur=offer.landed_eur,
                    image_url=offer.image_url,
                    condition=offer.condition,
                    seller=offer.seller,
                    product_id=offer.product_id,
                    has_history=offer.id in with_history,
                    last_seen_at=offer.last_seen_at,
                    shipping_eur=offer.shipping_eur,
                    source_attention=slug in attention,
                    in_stock=offer.in_stock,
                )
            )

    out.sort(key=lambda r: (r.price_eur is None, r.price_eur or 0))
    return out[: paging.limit]
