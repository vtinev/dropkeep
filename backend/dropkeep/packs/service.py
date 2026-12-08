"""Pack installation is transactional; runtime instances are rebuilt after commit."""

from __future__ import annotations

import hashlib
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from dropkeep.adapters.base import load_adapters, set_installed_adapters
from dropkeep.core.models import (
    Brochure,
    InstalledPack,
    Listing,
    Offer,
    Promotion,
    ScrapeRun,
    Source,
    Watch,
)
from dropkeep.packs.adapter import PackAdapter
from dropkeep.packs.schema import SourceDefinition, SourcePack, read_pack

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
    from dropkeep.config import settings
    from dropkeep.notify.telegram import get_setting, set_setting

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


# -- packs added from a link ---------------------------------------------------


def record_origin(row: InstalledPack, url: str, known: list[str]) -> None:
    """Remember the link and which stores it offered, so refresh can tell new ones apart."""
    row.origin = {"url": url, "known": sorted(set(known)), "dropped": [], "update": None}


async def plan_refresh(session: AsyncSession, pack_id: str, remote: SourcePack) -> dict:
    """What applying the pack fetched from the link would change. Changes nothing."""
    row = await session.get(InstalledPack, pack_id)
    if row is None or not (row.origin or {}).get("url"):
        raise ValueError("This pack was not added from a link")
    if remote.id != pack_id:
        raise ValueError(f"The link now holds pack '{remote.id}', not '{pack_id}'")
    installed = SourcePack.model_validate(row.document)
    current = {source.id: source for source in installed.sources}
    known = set(row.origin.get("known") or current)
    already_dropped = set(row.origin.get("dropped") or [])
    offered = {source.id for source in remote.sources}

    def named(sources) -> list[dict]:
        return [{"id": source.id, "name": source.name} for source in sources]

    updated = [s for s in remote.sources if s.id in current and s != current[s.id]]
    added = [s for s in remote.sources if s.id not in current and s.id not in known]
    dropped = [s for s in installed.sources if s.id not in offered]
    details = remote.model_dump(exclude={"sources"}) != installed.model_dump(exclude={"sources"})
    return {
        "pack_id": pack_id,
        "name": remote.name,
        "from_version": installed.version,
        "to_version": remote.version,
        "updated": named(updated),
        "added": named(added),
        "dropped": named(dropped),
        "changed": bool(updated or added or details or {s.id for s in dropped} - already_dropped),
    }


async def apply_refresh(session: AsyncSession, pack_id: str, remote: SourcePack) -> dict:
    """Update installed stores, add stores new to the pack (switched off), and keep stores
    the pack dropped while marking them. "Restore previous rules" undoes it."""
    plan = await plan_refresh(session, pack_id, remote)
    row = await session.get(InstalledPack, pack_id)
    current = {source["id"] for source in row.document["sources"]}
    added = {source["id"] for source in plan["added"]}
    subset = remote.model_copy(
        update={"sources": [s for s in remote.sources if s.id in current or s.id in added]}
    )
    if subset.sources:
        await install(session, subset, replace=True, activate=False)
    elif plan["changed"]:
        # Every installed store was dropped from the pack: only the details change.
        installed = SourcePack.model_validate(row.document)
        row.previous = row.document
        row.document = remote.model_copy(update={"sources": installed.sources}).model_dump(
            mode="json"
        )
    row.origin = {
        **(row.origin or {}),
        "known": sorted({source.id for source in remote.sources}),
        "dropped": [source["id"] for source in plan["dropped"]],
        "update": None,
        "check_error": None,
    }
    await session.flush()
    return plan


async def check_for_updates(session: AsyncSession) -> int:
    """Daily: note on each linked pack whether its link has changes. Applies nothing."""
    from dropkeep.core.models import utcnow
    from dropkeep.packs.remote import fetch_pack

    found = 0
    rows = (await session.scalars(sa.select(InstalledPack))).all()
    for row in rows:
        origin = dict(row.origin or {})
        if not origin.get("url"):
            continue
        checked_at = utcnow().isoformat(timespec="seconds")
        try:
            _document, remote = await fetch_pack(origin["url"])
            plan = await plan_refresh(session, row.id, remote)
        except Exception as exc:  # noqa: BLE001 - one bad link must not stop the others
            origin["check_error"] = str(exc)[:300]
            origin["checked_at"] = checked_at
        else:
            origin["check_error"] = None
            origin["checked_at"] = checked_at
            origin["update"] = (
                {
                    "version": plan["to_version"],
                    "updated": len(plan["updated"]),
                    "added": len(plan["added"]),
                    "dropped": len(plan["dropped"]),
                }
                if plan["changed"]
                else None
            )
            found += bool(plan["changed"])
        row.origin = origin  # reassign so the JSON change is saved
    await session.flush()
    return found
