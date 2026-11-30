"""Source-pack import/export and side-effect-free extraction previews."""

import asyncio
from typing import Literal

import httpx
import sqlalchemy as sa
import yaml
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError

from pricewatch.api.deps import Auth, Session
from pricewatch.core.models import InstalledPack, Source
from pricewatch.core.schemas import Filters
from pricewatch.packs import service
from pricewatch.packs.adapter import PackAdapter
from pricewatch.packs.schema import (
    SourceDefinition,
    SourcePack,
    describe_pack_error,
    read_pack,
)

router = APIRouter(prefix="/source-packs", tags=["source packs"], dependencies=[Auth])


class ImportRequest(BaseModel):
    document: str = Field(max_length=1_000_000)
    conflicts: Literal["keep", "replace"] = "keep"
    activate: bool = False


def parse_document(document: str) -> SourcePack:
    try:
        return read_pack(document)
    except (ValueError, yaml.YAMLError) as exc:
        raise HTTPException(
            422,
            {
                "message": "This file could not be imported.",
                "problems": describe_pack_error(exc, document),
            },
        ) from exc


async def refresh(session):
    await service.refresh_runtime(session)
    from pricewatch.tasks.scheduler import scheduler, sync_source_jobs

    if scheduler.running:
        await sync_source_jobs()


@router.get("/schema")
async def schema():
    return SourcePack.model_json_schema()


@router.get("/bundled")
async def bundled():
    return [pack.model_dump(mode="json") for pack in service.bundled_packs()]


@router.get("")
async def installed(session: Session):
    return [
        {"document": row.document, "can_rollback": row.previous is not None}
        for row in (
            await session.scalars(sa.select(InstalledPack).order_by(InstalledPack.id))
        ).all()
    ]


@router.post("/preview")
async def preview(session: Session, payload: ImportRequest):
    pack = parse_document(payload.document)
    try:
        changes = await service.preview(session, pack)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"pack": pack.model_dump(mode="json"), "sources": changes}


@router.post("/import")
async def import_pack(session: Session, payload: ImportRequest):
    pack = parse_document(payload.document)
    try:
        result = await service.install(
            session, pack, replace=payload.conflicts == "replace", activate=payload.activate
        )
        await session.commit()
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(422, str(exc)) from exc
    await refresh(session)
    return result


class TestRequest(BaseModel):
    source: SourceDefinition
    query: str = Field(default="", max_length=200)
    url: str | None = Field(default=None, max_length=2048)


@router.post("/test")
async def test_source(payload: TestRequest):
    if payload.source.adapter.type == "builtin":
        raise HTTPException(422, "Use the installed source Run action for bundled Python adapters")
    adapter = PackAdapter("preview", payload.source)
    try:
        async with asyncio.timeout(30):
            if payload.url:
                item = await adapter.fetch_item(payload.url)
                items = [item] if item else []
            else:
                items = [
                    item
                    async for item in adapter.search(payload.query, Filters(limit=5, max_pages=1))
                ]
    except httpx.HTTPStatusError:
        # The page answered with an error; report it as a diagnostic, not a failure.
        return {"items": [], "degraded": True, "diagnostics": adapter.diagnostics}
    except (ValueError, ValidationError, TimeoutError, OSError, httpx.HTTPError) as exc:
        raise HTTPException(422, f"Preview failed: {exc}") from exc
    return {
        "items": [item.model_dump(mode="json") for item in items],
        "degraded": adapter.degraded,
        "diagnostics": adapter.diagnostics,
    }


@router.get("/{pack_id}/export")
async def export(
    session: Session,
    pack_id: str,
    source: list[str] | None = Query(default=None, description="Export only these store IDs"),
):
    row = await session.get(InstalledPack, pack_id)
    if row is None:
        raise HTTPException(404, "Pack not found")
    pack = SourcePack.model_validate(row.document)
    if source is not None:
        try:
            pack = pack.only_sources(source)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    return pack.model_dump(mode="json")


@router.delete("/{pack_id}/sources/{source_id}")
async def remove_source(session: Session, pack_id: str, source_id: str):
    try:
        result = await service.remove_source(session, pack_id, source_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    await session.commit()
    await refresh(session)
    return result


@router.delete("/{pack_id}")
async def remove_pack(session: Session, pack_id: str):
    try:
        sources = await service.remove_pack(session, pack_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    await session.commit()
    await refresh(session)
    return {"removed": pack_id, "sources": sources}


@router.post("/{pack_id}/rollback")
async def rollback(session: Session, pack_id: str):
    row = await session.get(InstalledPack, pack_id)
    if row is None or row.previous is None:
        raise HTTPException(404, "No previous pack revision")
    previous = SourcePack.model_validate(row.previous)
    # Rollback is exact: definitions added by the current revision are disabled,
    # while their rows and history remain available for future reinstallation.
    retained = {service.source_slug(pack_id, source) for source in previous.sources}
    for source in (await session.scalars(sa.select(Source))).all():
        if (source.config or {}).get("pack_id") == pack_id and source.slug not in retained:
            source.enabled = False
    current = row.document
    await service.install(session, previous, replace=True, exact=True)
    row.previous = current
    await session.commit()
    await refresh(session)
    return {"restored": pack_id}


@router.post("/{pack_id}/disable")
async def disable(session: Session, pack_id: str):
    if await session.get(InstalledPack, pack_id) is None:
        raise HTTPException(404, "Pack not found")
    for source in (await session.scalars(sa.select(Source))).all():
        if (source.config or {}).get("pack_id") == pack_id:
            source.enabled = False
    await session.commit()
    await refresh(session)
    return {"disabled": pack_id}
