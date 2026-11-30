"""Source administration: health, config and the declarative-adapter wizard."""

from __future__ import annotations

import re
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException

from pricewatch.api.deps import Auth, Session
from pricewatch.core.models import ScrapeRun, Source
from pricewatch.core.schemas import ScrapeRunOut, SourceOut, SourceUpdate

router = APIRouter(prefix="/sources", tags=["sources"], dependencies=[Auth])

SLUG_RE = re.compile(r"^[a-z0-9_]{2,48}$")


@router.get("", response_model=list[SourceOut])
async def list_sources(session: Session, kind: str | None = None, enabled: bool | None = None):
    stmt = sa.select(Source)
    if kind:
        stmt = stmt.where(Source.kind == kind)
    if enabled is not None:
        stmt = stmt.where(Source.enabled.is_(enabled))
    return list((await session.execute(stmt.order_by(Source.kind, Source.name))).scalars())


@router.get("/health")
async def sources_health(session: Session) -> list[dict[str, Any]]:
    """Everything the Sources page needs in one request."""
    sources = list((await session.execute(sa.select(Source))).scalars())
    # Runs are numbered in start order, so the highest id is the latest run.
    latest_ids = sa.select(sa.func.max(ScrapeRun.id)).group_by(ScrapeRun.source_id)
    last_run = {
        run.source_id: run
        for run in (
            await session.execute(sa.select(ScrapeRun).where(ScrapeRun.id.in_(latest_ids)))
        ).scalars()
    }
    counts: dict[int, dict[str, int]] = {}
    for source_id, status, count in await session.execute(
        sa.select(ScrapeRun.source_id, ScrapeRun.status, sa.func.count()).group_by(
            ScrapeRun.source_id, ScrapeRun.status
        )
    ):
        counts.setdefault(source_id, {})[status] = count
    return [
        {
            **SourceOut.model_validate(source).model_dump(mode="json"),
            "last_run": (
                ScrapeRunOut.model_validate(last_run[source.id]).model_dump(mode="json")
                if source.id in last_run
                else None
            ),
            "run_counts": counts.get(source.id, {}),
            "in_cooldown": source.in_cooldown,
        }
        for source in sources
    ]


@router.patch("/{source_id}", response_model=SourceOut)
async def update_source(session: Session, source_id: int, payload: SourceUpdate):
    source = await session.get(Source, source_id)
    if source is None:
        raise HTTPException(404, "Source not found")
    if (source.config or {}).get("pack_id") and payload.config is not None:
        raise HTTPException(422, "Edit pack definitions through Source packs")
    for field, value in payload.model_dump(exclude_unset=True).items():
        if value is None:
            raise HTTPException(422, f"{field} cannot be null")
        setattr(source, field, value)
    if payload.enabled:
        # Re-enabling is an explicit "try again" - clear the block state.
        source.cooldown_until = None
        source.consecutive_blocks = 0
    await session.commit()
    from pricewatch.packs.service import refresh_runtime

    await refresh_runtime(session)
    from pricewatch.tasks.scheduler import scheduler, sync_source_jobs

    if scheduler.running:
        await sync_source_jobs()
    return source


@router.post("/{source_id}/run")
async def run_source_now(
    session: Session, source_id: int, query: str | None = None
) -> dict[str, Any]:
    source = await session.get(Source, source_id)
    if source is None:
        raise HTTPException(404, "Source not found")
    from pricewatch.tasks.runner import run_source, spawn_background

    spawn_background(
        run_source(source.slug, query=query, trigger="manual"), name=f"source-{source.slug}"
    )
    return {"started": True, "source": source.slug}


@router.post("/sync")
async def sync(session: Session) -> dict[str, Any]:
    """Re-read adapters and create rows for any new ones."""
    from pricewatch.adapters.base import load_adapters
    from pricewatch.tasks.runner import sync_sources

    load_adapters(force=True)
    created = await sync_sources(session)
    await session.commit()
    from pricewatch.packs.service import refresh_runtime

    await refresh_runtime(session)
    from pricewatch.tasks.scheduler import scheduler, sync_source_jobs

    if scheduler.running:
        await sync_source_jobs()
    return {"created": created}
