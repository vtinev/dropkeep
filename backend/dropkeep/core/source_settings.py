"""Per-source settings: the keys, cookies and options a source declares it needs.

A source lists `SettingField`s (built-in adapters in their `SourceSpec`, pack
sources in their definition). Values are stored per settings group in the
`settings` table under `source_settings:<group>`, never in a pack file, a
source's config or an export. Secrets are write-only through the API.

Adapters read values synchronously from an in-memory copy loaded at startup
and updated on every save.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dropkeep.packs.schema import SettingField

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

PREFIX = "source_settings:"

# Values that used to be global `.env` settings. They stay a fallback, so an
# existing `.env` keeps working until the value is set on the source.
LEGACY_ENV = {
    ("ebay", "client_id"): "ebay_client_id",
    ("ebay", "client_secret"): "ebay_client_secret",
    ("facebook", "cookie"): "facebook_cookie",
    ("facebook", "cities"): "facebook_cities",
}

_values: dict[str, dict[str, str]] = {}


def value(group: str, field: SettingField) -> str:
    """The saved value, else the legacy `.env` value, else the field's default."""
    saved = _values.get(group, {}).get(field.id)
    if saved:
        return saved
    legacy = LEGACY_ENV.get((group, field.id))
    if legacy:
        from dropkeep.config import settings

        if env := str(getattr(settings, legacy, "") or ""):
            return env
    return field.default


def missing(group: str, fields: list[SettingField]) -> list[str]:
    """Labels of required fields that have no value."""
    return [field.label for field in fields if field.required and not value(group, field)]


def describe(group: str, fields: list[SettingField]) -> list[dict[str, Any]]:
    """Fields with their state for the API: secrets only say whether they are set."""
    out = []
    for field in fields:
        current = value(group, field)
        entry = {**field.model_dump(), "set": bool(current)}
        if field.type != "secret":
            entry["value"] = current
        out.append(entry)
    return out


def validate(fields: list[SettingField], values: dict[str, Any]) -> dict[str, str]:
    """Check submitted values against the declared fields; '' clears a value."""
    by_id = {field.id: field for field in fields}
    unknown = set(values) - set(by_id)
    if unknown:
        raise ValueError(f"Unknown settings: {', '.join(sorted(unknown))}")
    clean: dict[str, str] = {}
    for key, raw in values.items():
        field = by_id[key]
        if raw is None:
            raw = ""
        if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
            raise ValueError(f"{field.label} must be text")
        text = str(raw).strip()
        if len(text) > 8000:
            raise ValueError(f"{field.label} is too long")
        if field.type != "secret" and ("\n" in text or "\r" in text):
            raise ValueError(f"{field.label} must be one line")
        if text and field.type == "number":
            try:
                float(text)
            except ValueError:
                raise ValueError(f"{field.label} must be a number") from None
        if text and field.type == "choice" and text not in field.options:
            raise ValueError(f"{field.label} must be one of: {', '.join(field.options)}")
        clean[key] = text
    return clean


async def load(session: AsyncSession) -> None:
    import sqlalchemy as sa

    from dropkeep.core.models import Setting

    rows = (await session.scalars(sa.select(Setting).where(Setting.key.like(f"{PREFIX}%")))).all()
    _values.clear()
    for row in rows:
        stored = (row.value or {}).get("value") or {}
        if isinstance(stored, dict):
            _values[row.key.removeprefix(PREFIX)] = {k: str(v) for k, v in stored.items() if v}


async def save(session: AsyncSession, group: str, values: dict[str, str]) -> None:
    """Merge validated values into a group; an empty value removes it."""
    from dropkeep.notify.telegram import set_setting

    merged = {**_values.get(group, {})}
    for key, text in values.items():
        if text:
            merged[key] = text
        else:
            merged.pop(key, None)
    await set_setting(session, f"{PREFIX}{group}", merged)
    _values[group] = merged


async def adopt_global_settings(session: AsyncSession) -> None:
    """Move values saved in global Settings (before they were per source) onto their source."""
    from dropkeep.core.models import Setting

    for (group, field_id), key in LEGACY_ENV.items():
        row = await session.get(Setting, key)
        if row is None:
            continue
        saved = (row.value or {}).get("value")
        if saved and not _values.get(group, {}).get(field_id):
            await save(session, group, {field_id: str(saved)})
        await session.delete(row)
