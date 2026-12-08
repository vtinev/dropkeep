"""Source-pack import/export and side-effect-free extraction previews."""

import asyncio
from typing import Any, Literal

import httpx
import sqlalchemy as sa
import yaml
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError

from dropkeep.api.deps import Auth, Session
from dropkeep.core.models import InstalledPack, Source
from dropkeep.core.schemas import Filters
from dropkeep.packs import remote, service
from dropkeep.packs.adapter import PackAdapter
from dropkeep.packs.schema import (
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
    # Set when the pack came from a link: the link, and every store id it offered.
    origin_url: str | None = Field(default=None, max_length=2048)
    origin_known: list[str] = Field(default_factory=list, max_length=200)


class LinkRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


class RefreshRequest(BaseModel):
    document: str = Field(max_length=1_000_000)


# Everything that can go wrong fetching a link, reported as "could not fetch".
_FETCH_ERRORS = (ValueError, OSError, TimeoutError, httpx.HTTPError)


async def fetch_linked(url: str) -> str:
    try:
        return await remote.download(url)
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            422, f"The link answered HTTP {exc.response.status_code}. Check that it is public."
        ) from exc
    except _FETCH_ERRORS as exc:
        raise HTTPException(422, f"Could not fetch the link: {exc}") from exc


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
    from dropkeep.tasks.scheduler import scheduler, sync_source_jobs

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
        {
            "document": row.document,
            "can_rollback": row.previous is not None,
            "origin": row.origin,
        }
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
        if payload.origin_url:
            row = await session.get(InstalledPack, pack.id)
            if row is not None:
                known = payload.origin_known or [source.id for source in pack.sources]
                service.record_origin(row, remote.resolve_link(payload.origin_url), known)
        await session.commit()
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(422, str(exc)) from exc
    await refresh(session)
    return result


@router.post("/link")
async def from_link(payload: LinkRequest):
    """Resolve a pack link: a GitHub repository lists its packs, a file is fetched."""
    try:
        target = remote.resolve_link(payload.url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if isinstance(target, remote.RepoLink):
        try:
            packs = await remote.list_repo_packs(target)
        except _FETCH_ERRORS as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"kind": "repo", "repo": f"{target.owner}/{target.repo}", "packs": packs}
    document = await fetch_linked(target)
    parse_document(document)
    return {"kind": "pack", "url": target, "document": document}


@router.post("/{pack_id}/refresh/preview")
async def refresh_preview(session: Session, pack_id: str):
    row = await session.get(InstalledPack, pack_id)
    if row is None or not (row.origin or {}).get("url"):
        raise HTTPException(404, "This pack was not added from a link")
    document = await fetch_linked(row.origin["url"])
    pack = parse_document(document)
    try:
        plan = await service.plan_refresh(session, pack_id, pack)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"plan": plan, "document": document}


@router.post("/{pack_id}/refresh")
async def refresh_apply(session: Session, pack_id: str, payload: RefreshRequest):
    """Apply the document the user reviewed in the refresh preview."""
    pack = parse_document(payload.document)
    try:
        plan = await service.apply_refresh(session, pack_id, pack)
        await session.commit()
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(422, str(exc)) from exc
    await refresh(session)
    return plan


class TestRequest(BaseModel):
    source: SourceDefinition
    query: str = Field(default="", max_length=200)
    url: str | None = Field(default=None, max_length=2048)
    # The pack the source belongs to, so values saved for an installed source are used.
    pack_id: str | None = Field(default=None, max_length=48)
    # Values for the source's declared settings, used for this test only.
    values: dict[str, str] = Field(default_factory=dict, max_length=10)


LOCAL_PACK_ID = "local.stores"


class LocalSourceRequest(BaseModel):
    source: SourceDefinition
    activate: bool = True
    # Values for the source's declared settings; saved with the source, never in the pack.
    values: dict[str, Any] = Field(default_factory=dict, max_length=10)


@router.post("/test")
async def test_source(payload: TestRequest):
    if payload.source.adapter.type == "builtin":
        raise HTTPException(422, "Use the installed source Run action for bundled Python adapters")
    slug = service.source_slug(payload.pack_id, payload.source) if payload.pack_id else "preview"
    adapter = PackAdapter(slug, payload.source, payload.values)
    if missing := adapter.missing_settings():
        raise HTTPException(422, f"Fill in {', '.join(missing)} to test this source")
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


@router.post("/local/sources")
async def save_local_source(session: Session, payload: LocalSourceRequest):
    """Add a source to "My stores", or replace the one with the same id.

    Used by agents: one definition in, one installed source out, without
    handling the rest of the pack.
    """
    from dropkeep.core import source_settings

    definition = payload.source
    if definition.adapter.type == "builtin":
        raise HTTPException(422, "Built-in adapters come with Dropkeep's own packs")
    try:
        values = source_settings.validate(definition.settings, payload.values)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    row = await session.get(InstalledPack, LOCAL_PACK_ID)
    if row is not None:
        current = SourcePack.model_validate(row.document)
        others = [source for source in current.sources if source.id != definition.id]
        pack = current.model_copy(update={"sources": [*others, definition]})
    else:
        pack = SourcePack(id=LOCAL_PACK_ID, name="My stores", sources=[definition])
    try:
        pack = SourcePack.model_validate(pack.model_dump(mode="json"))
        await service.install(session, pack, replace=True, activate=payload.activate)
    except (ValueError, ValidationError) as exc:
        await session.rollback()
        raise HTTPException(422, str(exc)) from exc
    slug = service.source_slug(LOCAL_PACK_ID, definition)
    if values:
        await source_settings.save(session, slug, values)
    await session.commit()
    await refresh(session)
    source = await session.scalar(sa.select(Source).where(Source.slug == slug))
    adapter = PackAdapter(slug, definition)
    return {
        "source_id": source.id if source else None,
        "slug": slug,
        "pack_id": LOCAL_PACK_ID,
        "enabled": bool(source and source.enabled),
        "needs_setup": adapter.missing_settings(),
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
