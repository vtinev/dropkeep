"""Store-chain promotions and brochures for the Promotions page."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Query

from pricewatch.adapters._promo import ChainAdapter
from pricewatch.adapters.base import all_adapters
from pricewatch.api.deps import Auth, Session, csv_list
from pricewatch.core.enums import PromoCategory, SourceKind
from pricewatch.core.models import Brochure, Promotion, Source
from pricewatch.promos import history, service
from pricewatch.promos.chains import CHAINS, SEGMENTS, chain_name
from pricewatch.promos.query import adapter_breadth as _adapter_breadth
from pricewatch.promos.query import base_conditions as _base_conditions
from pricewatch.promos.query import brochure_conditions
from pricewatch.promos.query import primary_sources as _primary_sources
from pricewatch.promos.query import text_conditions as _text_conditions

router = APIRouter(tags=["promotions"], dependencies=[Auth])

CATEGORY_LABELS: dict[str, str] = {
    PromoCategory.GROCERIES: "Groceries",
    PromoCategory.DRINKS: "Drinks",
    PromoCategory.HOUSEHOLD: "Household & beauty",
    PromoCategory.DIY: "DIY & tools",
    PromoCategory.GARDEN: "Garden",
    PromoCategory.HOME: "Home & furniture",
    PromoCategory.ELECTRONICS: "Electronics",
    PromoCategory.CLOTHING: "Clothing",
    PromoCategory.KIDS: "Kids & toys",
    PromoCategory.PETS: "Pets",
    PromoCategory.AUTO: "Car",
    PromoCategory.OTHER: "Other",
}

When = Literal["now", "upcoming", "all"]
Sort = Literal["discount", "price", "ending", "newest"]


def _segment_chains(segment: str | None) -> list[str]:
    return [c.slug for c in CHAINS.values() if c.segment == segment] if segment else []


async def _filtered(
    session: Session,
    *,
    q: str | None,
    when: When,
    category: str | None,
    chains: list[str],
    segment: str | None,
    min_discount: float | None,
    hide_card_only: bool,
    skip: frozenset[str] = frozenset(),
) -> list[sa.ColumnElement[bool]]:
    conditions = _base_conditions(when) + _text_conditions(q)
    primary = await _primary_sources(session)
    if primary is not None:
        conditions.append(primary)
    if category and "category" not in skip:
        conditions.append(Promotion.category == category)
    if "chains" not in skip:
        wanted = chains or _segment_chains(segment)
        if wanted:
            conditions.append(Promotion.chain.in_(wanted))
    if min_discount:
        conditions.append(Promotion.discount_pct >= min_discount)
    if hide_card_only:
        conditions.append(Promotion.loyalty.is_(None))
    return conditions


def _promotion_out(row: Promotion) -> dict[str, Any]:
    return {
        "id": row.id,
        "chain": row.chain,
        "chain_name": chain_name(row.chain),
        "title": row.title,
        "brand": row.brand,
        "url": row.url,
        "image_url": row.image_url,
        "price_eur": row.price_eur,
        "old_price_eur": row.old_price_eur,
        "discount_pct": row.discount_pct,
        "unit": row.unit,
        "category": row.category,
        "loyalty": row.loyalty,
        "valid_from": row.valid_from,
        "valid_to": row.valid_to,
        "first_seen_at": row.first_seen_at,
    }


@router.get("/promotions")
async def list_promotions(
    session: Session,
    q: str | None = None,
    category: str | None = None,
    chains: str | None = None,
    segment: str | None = None,
    when: When = "now",
    min_discount: Annotated[float | None, Query(ge=0, le=99)] = None,
    hide_card_only: bool = False,
    sort: Sort = "discount",
    limit: Annotated[int, Query(ge=1, le=200)] = 48,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    conditions = await _filtered(
        session,
        q=q,
        when=when,
        category=category,
        chains=csv_list(chains),
        segment=segment,
        min_discount=min_discount,
        hide_card_only=hide_card_only,
    )
    order = {
        "discount": (
            Promotion.discount_pct.desc().nulls_last(),
            Promotion.price_eur.asc().nulls_last(),
        ),
        "price": (Promotion.price_eur.asc().nulls_last(),),
        "ending": (
            Promotion.valid_to.asc().nulls_last(),
            Promotion.discount_pct.desc().nulls_last(),
        ),
        "newest": (Promotion.first_seen_at.desc(),),
    }[sort]
    total = (
        await session.execute(sa.select(sa.func.count()).select_from(Promotion).where(*conditions))
    ).scalar_one()
    rows = (
        await session.execute(
            sa.select(Promotion)
            .where(*conditions)
            .order_by(*order, Promotion.id)
            .limit(limit)
            .offset(offset)
        )
    ).scalars()
    rows = list(rows)
    verdicts = await history.insights(session, rows, service.today())
    return {
        "total": total,
        "items": [{**_promotion_out(row), "insight": verdicts.get(row.id)} for row in rows],
    }


@router.get("/promotions/facets")
async def promotion_facets(
    session: Session,
    q: str | None = None,
    category: str | None = None,
    chains: str | None = None,
    segment: str | None = None,
    when: When = "now",
    min_discount: Annotated[float | None, Query(ge=0, le=99)] = None,
    hide_card_only: bool = False,
) -> dict[str, Any]:
    """Counts for the filter chips. Each dimension is counted with the other
    filters applied but not its own, so chips show what selecting them yields."""
    common: dict[str, Any] = dict(
        q=q,
        when=when,
        category=category,
        chains=csv_list(chains),
        segment=segment,
        min_discount=min_discount,
        hide_card_only=hide_card_only,
    )
    by_category = dict(
        (
            await session.execute(
                sa.select(Promotion.category, sa.func.count())
                .where(*await _filtered(session, **common, skip=frozenset({"category"})))
                .group_by(Promotion.category)
            )
        ).all()
    )
    by_chain = dict(
        (
            await session.execute(
                sa.select(Promotion.chain, sa.func.count())
                .where(*await _filtered(session, **common, skip=frozenset({"chains"})))
                .group_by(Promotion.chain)
            )
        ).all()
    )
    brochure_chains = set(
        (
            await session.execute(
                sa.select(Brochure.chain).where(*brochure_conditions()).distinct()
            )
        ).scalars()
    )
    # Stores stay listed (with a zero count) while they have any live offers,
    # so the store row does not jump around as other filters change.
    with_offers = set(
        (
            await session.execute(
                sa.select(Promotion.chain).where(*_base_conditions("all")).distinct()
            )
        ).scalars()
    )
    covered = {
        chain
        for adapter in all_adapters().values()
        if isinstance(adapter, ChainAdapter)
        for chain in adapter.chains
    } | with_offers
    stores = [
        {
            **chain.as_dict(),
            "count": by_chain.get(chain.slug, 0),
            "has_brochures": chain.slug in brochure_chains,
            "has_offers": chain.slug in with_offers,
        }
        for chain in CHAINS.values()
        if chain.slug in covered or chain.slug in by_chain or chain.slug in brochure_chains
    ]
    return {
        "categories": [
            {
                "key": key.value,
                "label": CATEGORY_LABELS[key],
                "count": by_category.get(key.value, 0),
            }
            for key in PromoCategory
        ],
        "stores": stores,
        "segments": [{"key": key, "label": label} for key, (label, _) in SEGMENTS.items()],
        **await _status(session),
    }


@router.get("/brochures")
async def list_brochures(
    session: Session,
    chains: str | None = None,
    segment: str | None = None,
    when: When = "all",
) -> list[dict[str, Any]]:
    today = service.today()
    stmt = (
        sa.select(Brochure, Source.slug)
        .join(Source, Source.id == Brochure.source_id)
        .where(*brochure_conditions(when))
    )
    wanted = csv_list(chains) or _segment_chains(segment)
    if wanted:
        stmt = stmt.where(Brochure.chain.in_(wanted))
    breadth = _adapter_breadth()
    rows = (await session.execute(stmt)).all()
    # The same leaflet often comes from the chain and from an aggregator, with
    # different titles or dates. Per chain, keep only the most specific source;
    # the aggregator fills in for chains without their own adapter.
    best: dict[str, int] = {}
    for brochure, slug in rows:
        best[brochure.chain] = min(best.get(brochure.chain, 99), breadth.get(slug, 99))
    seen: set[tuple[str, str, date | None, date | None]] = set()
    out: list[dict[str, Any]] = []
    for brochure, slug in rows:
        if breadth.get(slug, 99) != best[brochure.chain]:
            continue
        key = (
            brochure.chain,
            brochure.title.strip().lower(),
            brochure.valid_from,
            brochure.valid_to,
        )
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "id": brochure.id,
                "chain": brochure.chain,
                "chain_name": chain_name(brochure.chain),
                "title": brochure.title,
                "url": brochure.url,
                "pdf_url": brochure.pdf_url,
                "cover_url": brochure.cover_url,
                "page_count": brochure.page_count,
                "valid_from": brochure.valid_from,
                "valid_to": brochure.valid_to,
                "upcoming": bool(brochure.valid_from and brochure.valid_from > today),
            }
        )
    out.sort(key=lambda b: (b["upcoming"], b["chain_name"].lower(), b["valid_from"] or date.min))
    return out


async def _status(session: Session) -> dict[str, Any]:
    rows = (
        await session.execute(
            sa.select(
                Source.slug, Source.name, Source.enabled, Source.last_run_at, Source.last_status
            )
            .where(Source.kind == SourceKind.CHAIN.value)
            .order_by(Source.name)
        )
    ).all()
    runs = [row.last_run_at for row in rows if row.enabled and row.last_run_at]
    return {
        "refreshing": service.refresh_running(),
        "last_updated": max(runs) if runs else None,
        "sources": [
            {
                "slug": row.slug,
                "name": row.name,
                "enabled": row.enabled,
                "last_run_at": row.last_run_at,
                "last_status": row.last_status,
            }
            for row in rows
        ],
    }


@router.get("/promotions/activity")
async def promotions_activity() -> dict[str, Any]:
    """Live view of store refreshes, brochure reading and AI calls (in memory,
    cheap: the Promotions page polls it every couple of seconds while busy)."""
    from pricewatch.promos.activity import activity

    return activity.snapshot() | {"refreshing": service.refresh_running()}


@router.post("/promotions/refresh")
async def refresh_promotions(session: Session) -> dict[str, Any]:
    slugs = await service.chain_slugs(session)
    started = service.start_refresh(slugs) if slugs else False
    return {"started": started, "already_running": not started and bool(slugs), "sources": slugs}
