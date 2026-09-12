"""Source administration: health, config and the declarative-adapter wizard."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

import sqlalchemy as sa
import yaml
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from pricewatch.api.deps import Auth, Paging, Session
from pricewatch.core.models import ScrapeRun, Source, utcnow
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
    now = utcnow()
    out = []
    for source in sources:
        last = (
            await session.execute(
                sa.select(ScrapeRun)
                .where(ScrapeRun.source_id == source.id)
                .order_by(ScrapeRun.started_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        recent = (
            await session.execute(
                sa.select(ScrapeRun.status, sa.func.count())
                .where(ScrapeRun.source_id == source.id)
                .group_by(ScrapeRun.status)
            )
        ).all()
        out.append(
            {
                **SourceOut.model_validate(source).model_dump(mode="json"),
                "last_run": ScrapeRunOut.model_validate(last).model_dump(mode="json") if last else None,
                "run_counts": {status: count for status, count in recent},
                "in_cooldown": bool(source.cooldown_until and source.cooldown_until > now),
            }
        )
    return out


@router.patch("/{source_id}", response_model=SourceOut)
async def update_source(session: Session, source_id: int, payload: SourceUpdate):
    source = await session.get(Source, source_id)
    if source is None:
        raise HTTPException(404, "Source not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(source, field, value)
    if payload.enabled:
        # Re-enabling is an explicit "try again" - clear the block state.
        source.cooldown_until = None
        source.consecutive_blocks = 0
    await session.commit()
    from pricewatch.tasks.scheduler import scheduler, sync_source_jobs

    if scheduler.running:
        await sync_source_jobs()
    return source


@router.post("/{source_id}/run")
async def run_source_now(session: Session, source_id: int, query: str | None = None) -> dict[str, Any]:
    source = await session.get(Source, source_id)
    if source is None:
        raise HTTPException(404, "Source not found")
    from pricewatch.tasks.runner import run_source

    asyncio.create_task(run_source(source.slug, query=query, trigger="manual"))
    return {"started": True, "source": source.slug}


@router.get("/{source_id}/runs", response_model=list[ScrapeRunOut])
async def list_runs(session: Session, source_id: int, paging: Paging):
    stmt = (
        sa.select(ScrapeRun)
        .where(ScrapeRun.source_id == source_id)
        .order_by(ScrapeRun.started_at.desc())
        .limit(paging.limit)
        .offset(paging.offset)
    )
    return list((await session.execute(stmt)).scalars())


@router.post("/sync")
async def sync(session: Session) -> dict[str, Any]:
    """Re-read adapters and create rows for any new ones."""
    from pricewatch.adapters.base import load_adapters
    from pricewatch.tasks.runner import sync_sources

    load_adapters(force=True)
    created = await sync_sources(session)
    await session.commit()
    from pricewatch.tasks.scheduler import scheduler, sync_source_jobs

    if scheduler.running:
        await sync_source_jobs()
    return {"created": created}


# --------------------------------------------------------------------------
# Declarative adapter wizard
# --------------------------------------------------------------------------
class DeclarativeDraft(BaseModel):
    # The YAML key is `list`, but a field of that name would shadow the builtin
    # for every annotation evaluated after it, so it is exposed via an alias.
    model_config = ConfigDict(populate_by_name=True)

    slug: str
    name: str | None = None
    kind: str = "retailer"
    listing_kind: str | None = None
    base_url: str
    country: str = "BG"
    tier: str = "http"
    currency: str = "EUR"
    rate_limit_rps: float = 0.2
    schedule_minutes: int = 60
    default_condition: str | None = None
    search: dict[str, Any] = Field(default_factory=dict)
    list_selectors: dict[str, Any] = Field(default_factory=dict, alias="list")
    detail: dict[str, Any] = Field(default_factory=dict)
    categories: list[str] = Field(default_factory=list)

    def to_config(self) -> dict[str, Any]:
        config = self.model_dump(exclude_none=True, by_alias=True)
        config["name"] = self.name or self.slug.title()
        return {k: v for k, v in config.items() if v not in ({}, [])}


def _declarative_dir() -> Path:
    from pricewatch.adapters.declarative_engine import DECLARATIVE_DIR

    DECLARATIVE_DIR.mkdir(parents=True, exist_ok=True)
    return DECLARATIVE_DIR


@router.post("/declarative/validate")
async def validate_declarative_source(draft: DeclarativeDraft) -> dict[str, Any]:
    from pricewatch.adapters.declarative_engine import validate_declarative

    problems = validate_declarative(draft.to_config())
    if not SLUG_RE.match(draft.slug):
        problems.append("slug must be lowercase letters, digits or underscore (2-48 chars)")
    return {"valid": not problems, "problems": problems}


@router.post("/declarative/preview")
async def preview_declarative_source(draft: DeclarativeDraft, query: str = "test") -> dict[str, Any]:
    """Run a draft adapter without saving it - the wizard's live preview."""
    from pricewatch.adapters.declarative_engine import DeclarativeAdapter, validate_declarative
    from pricewatch.core.schemas import Filters

    config = draft.to_config()
    problems = validate_declarative(config)
    if problems:
        return {"ok": False, "problems": problems, "items": []}

    adapter = DeclarativeAdapter(config)
    items = []
    try:
        async for item in adapter.search(query, Filters(limit=5, max_pages=1)):
            items.append(item.model_dump(mode="json", exclude_none=True))
    except Exception as exc:
        return {"ok": False, "problems": [f"{type(exc).__name__}: {exc}"], "items": []}
    return {
        "ok": bool(items),
        "problems": [] if items else ["No items parsed - check the list.item selector"],
        "degraded": adapter.degraded,
        "items": items,
    }


@router.post("/declarative", status_code=201)
async def create_declarative_source(session: Session, draft: DeclarativeDraft) -> dict[str, Any]:
    from pricewatch.adapters.base import load_adapters
    from pricewatch.adapters.declarative_engine import validate_declarative
    from pricewatch.tasks.runner import sync_sources

    config = draft.to_config()
    problems = validate_declarative(config)
    if not SLUG_RE.match(draft.slug):
        problems.append("invalid slug")
    if problems:
        raise HTTPException(400, {"problems": problems})

    path = _declarative_dir() / f"{draft.slug}.yaml"
    if path.exists():
        raise HTTPException(409, f"Adapter '{draft.slug}' already exists")
    path.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False))

    load_adapters(force=True)
    created = await sync_sources(session)
    await session.commit()
    from pricewatch.tasks.scheduler import scheduler, sync_source_jobs

    if scheduler.running:
        await sync_source_jobs()
    return {"created": True, "path": str(path), "sources_created": created}


@router.get("/declarative/{slug}")
async def read_declarative_source(slug: str) -> dict[str, Any]:
    path = _declarative_dir() / f"{slug}.yaml"
    if not path.exists():
        raise HTTPException(404, "No declarative adapter with that slug")
    return {"slug": slug, "config": yaml.safe_load(path.read_text()), "path": str(path)}


@router.put("/declarative/{slug}")
async def update_declarative_source(session: Session, slug: str, draft: DeclarativeDraft) -> dict[str, Any]:
    from pricewatch.adapters.base import load_adapters

    path = _declarative_dir() / f"{slug}.yaml"
    if not path.exists():
        raise HTTPException(404, "No declarative adapter with that slug")
    if draft.slug != slug:
        raise HTTPException(400, "slug cannot be changed")
    path.write_text(yaml.safe_dump(draft.to_config(), allow_unicode=True, sort_keys=False))
    load_adapters(force=True)
    return {"updated": True}


@router.delete("/declarative/{slug}", status_code=204)
async def delete_declarative_source(slug: str):
    from pricewatch.adapters.base import load_adapters

    path = _declarative_dir() / f"{slug}.yaml"
    if not path.exists():
        raise HTTPException(404, "No declarative adapter with that slug")
    path.unlink()
    load_adapters(force=True)
