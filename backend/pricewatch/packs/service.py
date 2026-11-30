"""Pack installation is transactional; runtime instances are rebuilt after commit."""

from __future__ import annotations

import hashlib
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from pricewatch.adapters.base import load_adapters, set_installed_adapters
from pricewatch.core.models import (
    Brochure,
    InstalledPack,
    Listing,
    Offer,
    Promotion,
    ScrapeRun,
    Source,
    Watch,
)
from pricewatch.packs.adapter import PackAdapter
from pricewatch.packs.schema import SourceDefinition, SourcePack, read_pack

BUNDLED = Path(__file__).parent / "bundled"


def bundled_packs() -> list[SourcePack]:
    return [read_pack(path.read_text()) for path in sorted(BUNDLED.glob("*.json"))]


def source_slug(pack_id: str, definition: SourceDefinition) -> str:
    if definition.adapter.type == "builtin":
        return definition.adapter.name  # preserve historic IDs and hard-coded adapter identities
    identity = f"{pack_id}/{definition.id}"
    return f"pack_{hashlib.sha256(identity.encode()).hexdigest()[:24]}"


def check_capabilities(pack: SourcePack) -> None:
    builtins = load_adapters()
    for source in pack.sources:
        if source.adapter.type != "builtin":
            continue
        adapter = builtins.get(source.adapter.name)
        if adapter is None:
            raise ValueError(
                f"Bundled adapter '{source.adapter.name}' is not available in this release"
            )
        if source.base_url.rstrip("/") != adapter.spec.base_url.rstrip("/"):
            raise ValueError(
                f"Bundled adapter '{source.adapter.name}' cannot be retargeted to another store"
            )


async def preview(session: AsyncSession, pack: SourcePack) -> list[dict]:
    check_capabilities(pack)
    installed = await session.get(InstalledPack, pack.id)
    old = {s["id"]: s for s in installed.document["sources"]} if installed else {}
    result = []
    for source in pack.sources:
        row = await session.scalar(
            sa.select(Source).where(Source.slug == source_slug(pack.id, source))
        )
        owner = (row.config or {}).get("pack_id") if row else None
        if owner and owner != pack.id:
            raise ValueError(f"{source.name} is already owned by pack '{owner}'")
        state = (
            "added"
            if source.id not in old
            else ("unchanged" if source.model_dump(mode="json") == old[source.id] else "conflict")
        )
        result.append(
            {"id": source.id, "name": source.name, "country": source.country, "state": state}
        )
    return result


async def install(
    session: AsyncSession,
    pack: SourcePack,
    *,
    replace: bool = False,
    activate: bool = False,
    exact: bool = False,
) -> dict:
    changes = await preview(session, pack)
    installed = await session.get(InstalledPack, pack.id)
    previous = SourcePack.model_validate(installed.document) if installed else None
    old = {source.id: source for source in previous.sources} if previous else {}
    merged = {} if exact else dict(old)
    for source in pack.sources:
        if source.id not in old or replace or source == old[source.id]:
            merged[source.id] = source
    effective = pack.model_copy(update={"sources": list(merged.values())})
    document = effective.model_dump(mode="json")
    if installed and installed.document == document:
        return {"changed": False, "sources": changes}
    if installed:
        installed.previous = installed.document
        installed.document = document
    else:
        session.add(InstalledPack(id=pack.id, document=document))
    builtins = load_adapters()
    for source in effective.sources:
        slug = source_slug(pack.id, source)
        row = await session.scalar(sa.select(Source).where(Source.slug == slug))
        builtin = builtins.get(source.adapter.name) if source.adapter.type == "builtin" else None
        if row is None:
            row = Source(
                slug=slug,
                name=source.name,
                kind=source.kind,
                base_url=source.base_url,
                country=source.country,
                schedule_minutes=source.schedule_minutes,
                rate_limit_rps=source.rate_limit_rps,
                enabled=activate and not (builtin and builtin.spec.opt_in),
                default_tier=builtin.spec.default_tier.value if builtin else "http",
                config={
                    **builtin.spec.config,
                    "opt_in": builtin.spec.opt_in,
                    "notes": builtin.spec.notes,
                }
                if builtin
                else {},
            )
            session.add(row)
        row.name, row.country, row.base_url = source.name, source.country, source.base_url
        row.config = {**(row.config or {}), "pack_id": pack.id, "definition_id": source.id}
    await session.flush()
    return {"changed": True, "sources": changes}


async def _has_history(session: AsyncSession, source_id: int) -> bool:
    """True when observations, runs or watches refer to the source."""
    for model in (Offer, Listing, Promotion, Brochure, ScrapeRun):
        found = await session.scalar(
            sa.select(model.id).where(model.source_id == source_id).limit(1)
        )
        if found is not None:
            return True
    watches = await session.scalars(sa.select(Watch.source_ids))
    return any(source_id in (ids or []) for ids in watches)


async def _retire_source(session: AsyncSession, pack_id: str, definition: SourceDefinition) -> dict:
    """Delete a source row without history; otherwise switch it off and keep it."""
    row = await session.scalar(
        sa.select(Source).where(Source.slug == source_slug(pack_id, definition))
    )
    result = {"id": definition.id, "name": definition.name, "removed": True, "disabled": False}
    if row is None:
        return result
    if await _has_history(session, row.id):
        row.enabled = False
        return {**result, "removed": False, "disabled": True, "reason": "has history"}
    await session.delete(row)
    return result


async def remove_source(session: AsyncSession, pack_id: str, definition_id: str) -> dict:
    """Remove one store from an installed pack; the old rules stay restorable."""
    installed = await session.get(InstalledPack, pack_id)
    if installed is None:
        raise LookupError("Pack not found")
    pack = SourcePack.model_validate(installed.document)
    definition = next((source for source in pack.sources if source.id == definition_id), None)
    if definition is None:
        raise LookupError("Store not found in this pack")
    if len(pack.sources) == 1:
        raise ValueError("Remove the pack instead.")
    remaining = [source for source in pack.sources if source.id != definition_id]
    installed.previous = installed.document
    installed.document = pack.model_copy(update={"sources": remaining}).model_dump(mode="json")
    result = await _retire_source(session, pack_id, definition)
    await session.flush()
    return result


async def remove_pack(session: AsyncSession, pack_id: str) -> list[dict]:
    """Uninstall a pack; stores with history stay, switched off."""
    installed = await session.get(InstalledPack, pack_id)
    if installed is None:
        raise LookupError("Pack not found")
    pack = SourcePack.model_validate(installed.document)
    results = [await _retire_source(session, pack_id, source) for source in pack.sources]
    await session.delete(installed)
    await session.flush()
    return results


async def refresh_runtime(session: AsyncSession) -> None:
    """Keep running crawls on their original instances; swap the registry as a whole."""
    builtins = load_adapters()
    definitions = {}
    for pack in (await session.scalars(sa.select(InstalledPack))).all():
        document = SourcePack.model_validate(pack.document)
        for source in document.sources:
            definitions[source_slug(pack.id, source)] = source
    active = {}
    for source in (await session.scalars(sa.select(Source))).all():
        definition = definitions.get(source.slug)
        if definition and definition.adapter.type != "builtin":
            adapter = PackAdapter(source.slug, definition)
            adapter.spec.rate_limit_rps = source.rate_limit_rps
            active[source.slug] = adapter
        elif source.slug in builtins:
            active[source.slug] = builtins[source.slug]
    set_installed_adapters(active)


async def adopt_existing_sources(session: AsyncSession) -> None:
    """One-time migration: keep every row, enabled flag, schedule, and watch ID."""
    from pricewatch.config import settings
    from pricewatch.notify.telegram import get_setting, set_setting

    if await get_setting(session, "source_packs_migrated", False):
        return
    sources = (await session.scalars(sa.select(Source))).all()
    if sources:
        slugs = {source.slug for source in sources}
        for pack in bundled_packs():
            selected = [source for source in pack.sources if source_slug(pack.id, source) in slugs]
            if selected:
                await install(session, pack.model_copy(update={"sources": selected}))
        # Old installations used these defaults; preserve them when not explicitly configured.
        for key, value in {
            "timezone": "Europe/Sofia",
            "locale": "bg-BG",
            "llm_enabled": True,
        }.items():
            value = await get_setting(
                session, key, getattr(settings, key) if key in settings.model_fields_set else value
            )
            await set_setting(session, key, value)
            setattr(settings, key, value)
    await set_setting(session, "source_packs_migrated", True)
