"""Source administration: health, config and the declarative-adapter wizard."""

from __future__ import annotations

import re
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from dropkeep.api.deps import Auth, Session
from dropkeep.core.models import ScrapeRun, Source
from dropkeep.core.schemas import ScrapeRunOut, SourceOut, SourceUpdate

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
            **_setup_state(source.slug),
            "config": _current_config(source),
        }
        for source in sources
    ]


def _current_config(source: Source) -> dict[str, Any]:
    """The stored config, with a built-in adapter's notes as the code has them now.

    Notes are copied when a store is installed, so older rows can carry outdated advice.
    """
    from dropkeep.adapters.base import load_adapters

    config = dict(source.config or {})
    builtin = load_adapters().get(source.slug)
    if builtin is not None and builtin.spec.notes:
        config["notes"] = builtin.spec.notes
    return config


def _setup_state(slug: str) -> dict[str, Any]:
    """Whether a source declares settings, and which required ones are empty."""
    from dropkeep.adapters.base import get_adapter

    adapter = get_adapter(slug)
    if adapter is None:
        return {"has_settings": False, "needs_setup": []}
    return {"has_settings": bool(adapter.spec.settings), "needs_setup": adapter.missing_settings()}


class SourceSettingsUpdate(BaseModel):
    values: dict[str, Any]


async def _adapter_for(session: Session, source_id: int):
    from dropkeep.adapters.base import get_adapter

    source = await session.get(Source, source_id)
    if source is None:
        raise HTTPException(404, "Source not found")
    adapter = get_adapter(source.slug)
    if adapter is None:
        raise HTTPException(409, "This source has no adapter loaded")
    return source, adapter


def _settings_out(source: Source, adapter) -> dict[str, Any]:
    from dropkeep.core import source_settings

    shared = sorted(
        other.spec.name
        for other in _adapters_in_group(adapter.settings_group)
        if other.slug != source.slug
    )
    return {
        "source_id": source.id,
        "group": adapter.settings_group,
        "shared_with": shared,
        "fields": source_settings.describe(adapter.settings_group, adapter.spec.settings),
        "needs_setup": adapter.missing_settings(),
    }


def _adapters_in_group(group: str):
    from dropkeep.adapters.base import all_adapters

    return [a for a in all_adapters().values() if a.spec.settings and a.settings_group == group]


@router.get("/{source_id}/settings")
async def read_source_settings(session: Session, source_id: int) -> dict[str, Any]:
    """The values this source declared it needs; secrets only say whether they are set."""
    source, adapter = await _adapter_for(session, source_id)
    return _settings_out(source, adapter)


@router.put("/{source_id}/settings")
async def update_source_settings(
    session: Session, source_id: int, payload: SourceSettingsUpdate
) -> dict[str, Any]:
    """Save values for the source's declared settings; an empty value clears one."""
    from dropkeep.core import source_settings

    source, adapter = await _adapter_for(session, source_id)
    try:
        values = source_settings.validate(adapter.spec.settings, payload.values)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    await source_settings.save(session, adapter.settings_group, values)
    await session.commit()
    for other in _adapters_in_group(adapter.settings_group):
        # Credentials changed: drop any token issued for the old ones.
        if hasattr(other, "_token"):
            other._token = None
    return _settings_out(source, adapter)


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
    from dropkeep.packs.service import refresh_runtime

    await refresh_runtime(session)
    from dropkeep.tasks.scheduler import scheduler, sync_source_jobs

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
    from dropkeep.tasks.runner import run_source, spawn_background

    spawn_background(
        run_source(source.slug, query=query, trigger="manual"), name=f"source-{source.slug}"
    )
    return {"started": True, "source": source.slug}


@router.post("/sync")
async def sync(session: Session) -> dict[str, Any]:
    """Re-read adapters and create rows for any new ones."""
    from dropkeep.adapters.base import load_adapters
    from dropkeep.tasks.runner import sync_sources

    load_adapters(force=True)
    created = await sync_sources(session)
    await session.commit()
    from dropkeep.packs.service import refresh_runtime

    await refresh_runtime(session)
    from dropkeep.tasks.scheduler import scheduler, sync_source_jobs

    if scheduler.running:
        await sync_source_jobs()
    return {"created": created}
