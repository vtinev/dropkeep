"""Settings, Telegram pairing, LLM status and scheduler introspection."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from aiogram.exceptions import TelegramAPIError
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from dropkeep.api.deps import Auth, Session
from dropkeep.config import settings
from dropkeep.notify.telegram import get_setting, set_setting

router = APIRouter(tags=["system"], dependencies=[Auth])

# Keys the UI is allowed to write, with their defaults.
EDITABLE = {
    "telegram_bot_token": lambda: settings.telegram_bot_token,
    "telegram_chat_id": lambda: settings.telegram_chat_id,
    "digest_hour": lambda: settings.digest_hour,
    "digest_minute": lambda: settings.digest_minute,
    "quiet_hours_start": lambda: settings.quiet_hours_start,
    "quiet_hours_end": lambda: settings.quiet_hours_end,
    "llm_model": lambda: settings.llm_model,
    "embed_model": lambda: settings.embed_model,
    "llm_enabled": lambda: settings.llm_enabled,
    "llm_provider": lambda: settings.llm_provider,
    "lm_studio_url": lambda: settings.lm_studio_url,
    "default_drop_threshold_pct": lambda: settings.default_drop_threshold_pct,
    "deal_alerts_enabled": lambda: settings.deal_alerts_enabled,
    "deal_alerts_scope": lambda: settings.deal_alerts_scope,
    "deal_min_discount_pct": lambda: settings.deal_min_discount_pct,
    "public_url": lambda: settings.public_url,
    # Connections and keys that used to need an .env edit and a restart.
    "ebay_client_id": lambda: settings.ebay_client_id,
    "ebay_client_secret": lambda: settings.ebay_client_secret,
    "facebook_cookie": lambda: settings.facebook_cookie,
    "facebook_cities": lambda: settings.facebook_cities,
    "lm_studio_api_key": lambda: settings.lm_studio_api_key,
    "ollama_url": lambda: settings.ollama_url,
    "llm_vision_model": lambda: settings.llm_vision_model,
    "brochure_extract_enabled": lambda: settings.brochure_extract_enabled,
    "brochure_extract_max_pages": lambda: settings.brochure_extract_max_pages,
    # Scraping limits.
    "user_agent": lambda: settings.user_agent,
    "default_rate_limit_rps": lambda: settings.default_rate_limit_rps,
    "http_timeout_seconds": lambda: settings.http_timeout_seconds,
    "max_retries": lambda: settings.max_retries,
    "http_cache_ttl_seconds": lambda: settings.http_cache_ttl_seconds,
}

# Write-only: reads report only whether a value is set, never the value.
SECRETS = {"telegram_bot_token", "ebay_client_secret", "facebook_cookie", "lm_studio_api_key"}

# Copied from the database onto `settings` at startup. Telegram keys are read from
# the database when used, so they stay out.
RUNTIME_KEYS = tuple(k for k in EDITABLE if k not in {"telegram_bot_token", "telegram_chat_id"})


class SettingsPatch(BaseModel):
    values: dict[str, Any]


class TelegramConfigure(BaseModel):
    token: str


def _hour(key: str, value: Any) -> int:
    """Return an hour of the day, 0 to 23."""
    if type(value) is not int or not 0 <= value <= 23:
        raise HTTPException(422, f"{key} must be an integer from 0 to 23")
    return value


def _minute(key: str, value: Any) -> int:
    """Return a minute of the hour, 0 to 59."""
    if type(value) is not int or not 0 <= value <= 59:
        raise HTTPException(422, f"{key} must be an integer from 0 to 59")
    return value


def _percentage(low: float, high: float) -> Callable[[str, Any], float]:
    """Return a validator for a number between low and high, stored as a float."""

    def validate(key: str, value: Any) -> float:
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not low <= value <= high
        ):
            raise HTTPException(422, f"{key} must be from {low:g} to {high:g}")
        return float(value)

    return validate


def _boolean(key: str, value: Any) -> bool:
    """Return a strict boolean."""
    if type(value) is not bool:
        raise HTTPException(422, f"{key} must be a boolean")
    return value


def _choice(*options: str) -> Callable[[str, Any], str]:
    """Return a validator accepting only the given options."""

    def validate(key: str, value: Any) -> str:
        if value not in options:
            raise HTTPException(422, f"{key} must be {' or '.join(options)}")
        return value

    return validate


def _public_url(key: str, value: Any) -> str:
    """Return a full HTTP(S) address without a trailing slash, or an empty string."""
    value = str(value or "").strip().rstrip("/")
    parsed = urlparse(value)
    if value and (parsed.scheme not in {"http", "https"} or not parsed.netloc):
        raise HTTPException(422, f"{key} must be a full HTTP(S) address or empty")
    return value[:300]


def _service_url(key: str, value: Any) -> str:
    """Return a full HTTP(S) URL for a model server."""
    parsed = urlparse(str(value))
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(422, f"{key} must be a full HTTP(S) URL")
    return str(value)[:500]


def _secret(key: str, value: Any) -> str:
    """Return a trimmed secret; an empty string clears it."""
    value = str(value or "").strip()
    if len(value) > 8000:
        raise HTTPException(422, f"{key} is too long")
    return value


def _text(limit: int, *, required: bool = False) -> Callable[[str, Any], str]:
    """Return a validator for a single-line string of at most `limit` characters."""

    def validate(key: str, value: Any) -> str:
        value = str(value or "").strip()
        if "\n" in value or len(value) > limit or (required and not value):
            raise HTTPException(
                422, f"{key} must be one line of {'1-' if required else 'up to '}{limit} characters"
            )
        return value

    return validate


def _number(low: float, high: float, kind: type = float) -> Callable[[str, Any], Any]:
    """Return a validator for a number from low to high, as int or float."""

    def validate(key: str, value: Any) -> Any:
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not low <= value <= high
            or (kind is int and value != int(value))
        ):
            raise HTTPException(422, f"{key} must be from {low:g} to {high:g}")
        return kind(value)

    return validate


def _optional_model_name(key: str, value: Any) -> str:
    """Return a model name, or an empty string for none."""
    return _model_name(key, value) if str(value or "").strip() else ""


def _model_name(key: str, value: Any) -> str:
    """Return a trimmed model name of 1 to 200 characters."""
    value = str(value).strip()
    if not value or len(value) > 200:
        raise HTTPException(422, f"{key} must be 1-200 characters")
    return value


# Settings without an entry are stored as given.
SETTING_VALIDATORS: dict[str, Callable[[str, Any], Any]] = {
    "digest_hour": _hour,
    "quiet_hours_start": _hour,
    "quiet_hours_end": _hour,
    "digest_minute": _minute,
    "default_drop_threshold_pct": _percentage(0, 100),
    "deal_min_discount_pct": _percentage(15, 90),
    "llm_enabled": _boolean,
    "deal_alerts_enabled": _boolean,
    "deal_alerts_scope": _choice("interests", "all"),
    "llm_provider": _choice("ollama", "lm_studio"),
    "public_url": _public_url,
    "lm_studio_url": _service_url,
    "llm_model": _model_name,
    "embed_model": _model_name,
    "ebay_client_id": _text(200),
    "ebay_client_secret": _secret,
    "facebook_cookie": _secret,
    "lm_studio_api_key": _secret,
    "facebook_cities": _text(500),
    "ollama_url": _service_url,
    "llm_vision_model": _optional_model_name,
    "brochure_extract_enabled": _boolean,
    "brochure_extract_max_pages": _number(1, 200, int),
    "user_agent": _text(400, required=True),
    "default_rate_limit_rps": _number(0.01, 5),
    "http_timeout_seconds": _number(5, 180),
    "max_retries": _number(0, 8, int),
    "http_cache_ttl_seconds": _number(0, 86400, int),
}


def _validated_setting(key: str, value: Any) -> Any:
    validator = SETTING_VALIDATORS.get(key)
    return validator(key, value) if validator else value


@router.get("/settings")
async def read_settings(session: Session) -> dict[str, Any]:
    out = {}
    for key, default in EDITABLE.items():
        value = await get_setting(session, key, default())
        # Never echo a secret back; the UI only needs to know it is set.
        out[key] = bool(value) if key in SECRETS else value
    return out


@router.patch("/settings")
async def update_settings(session: Session, patch: SettingsPatch) -> dict[str, Any]:
    unknown = set(patch.values) - set(EDITABLE)
    if unknown:
        raise HTTPException(400, f"Unknown settings: {sorted(unknown)}")
    # Validate everything first, so a rejected value cannot leave earlier ones applied.
    validated = {key: _validated_setting(key, value) for key, value in patch.values.items()}
    for key, value in validated.items():
        await set_setting(session, key, value)
        if hasattr(settings, key) and key not in {"telegram_bot_token", "telegram_chat_id"}:
            setattr(settings, key, value)
    if set(patch.values) & {
        "llm_model",
        "embed_model",
        "llm_enabled",
        "llm_provider",
        "lm_studio_url",
        "lm_studio_api_key",
        "ollama_url",
        "llm_vision_model",
    }:
        from dropkeep.llm.client import llm

        llm.reset()
    if set(patch.values) & {"ebay_client_id", "ebay_client_secret"}:
        # Drop a token issued for the old keys.
        from dropkeep.adapters.base import load_adapters

        ebay = load_adapters().get("ebay")
        if ebay is not None:
            ebay._token = None
    await session.commit()
    if set(patch.values) & {"digest_hour", "digest_minute"}:
        from dropkeep.tasks.scheduler import reschedule_runtime_jobs, scheduler

        if scheduler.running:
            reschedule_runtime_jobs()
    return await read_settings(session)


# --------------------------------------------------------------------------
# Telegram pairing
# --------------------------------------------------------------------------
@router.post("/telegram/configure")
async def telegram_configure(session: Session, config: TelegramConfigure) -> dict[str, Any]:
    """Validate a BotFather token before storing it; never return the token."""
    from aiogram import Bot

    token = config.token.strip()
    if not token:
        raise HTTPException(400, "Enter the bot token from @BotFather.")
    bot = Bot(token=token)
    try:
        me = await bot.get_me()
    except TelegramAPIError as exc:
        raise HTTPException(400, "Telegram rejected this bot token.") from exc
    finally:
        await bot.session.close()

    old_token = await get_setting(session, "telegram_bot_token", settings.telegram_bot_token)
    await set_setting(session, "telegram_bot_token", token)
    await set_setting(session, "telegram_bot_username", me.username or "")
    if old_token and old_token != token:
        await set_setting(session, "telegram_chat_id", "")
        await set_setting(session, "telegram_pairing_code", "")
    await session.commit()
    return {"configured": True, "paired": False, "bot_username": me.username}


@router.post("/telegram/pair")
async def create_pairing_code(session: Session) -> dict[str, Any]:
    """Issue a one-time code; the user sends `/start <code>` to the bot.

    Pairing this way means the chat id never has to be looked up by hand, and
    the bot can safely ignore every chat that has not presented the code.
    """
    token = await get_setting(session, "telegram_bot_token", settings.telegram_bot_token)
    if not token:
        raise HTTPException(400, "Save a Telegram bot token first.")
    username = await get_setting(session, "telegram_bot_username", "")
    code = secrets.token_urlsafe(12)
    await set_setting(session, "telegram_pairing_code", code)
    await session.commit()
    deep_link = f"https://t.me/{username}?start={code}" if username else None
    return {
        "code": code,
        "instructions": f"Send this to your bot: /start {code}",
        "bot_username": username or None,
        "deep_link": deep_link,
    }


@router.get("/telegram/status")
async def telegram_status(session: Session) -> dict[str, Any]:
    token = await get_setting(session, "telegram_bot_token", settings.telegram_bot_token)
    chat = await get_setting(session, "telegram_chat_id", settings.telegram_chat_id)
    username = await get_setting(session, "telegram_bot_username", "")
    return {
        "configured": bool(token),
        "paired": bool(chat),
        "chat_id": chat or None,
        "bot_username": username or None,
    }


@router.post("/telegram/test")
async def telegram_test(session: Session) -> dict[str, Any]:
    from dropkeep.notify.telegram import send_message

    ok = await send_message(session, "✅ Dropkeep is connected.")
    return {"sent": ok}


# --------------------------------------------------------------------------
# LLM
# --------------------------------------------------------------------------
@router.get("/llm/status")
async def llm_status() -> dict[str, Any]:
    from dropkeep.llm.client import llm
    from dropkeep.llm.embeddings import describe_backend

    info = await describe_backend()
    return {
        **info,
        "provider": settings.llm_provider,
        "url": llm.url,
        "chat_model": settings.llm_model,
        "enabled": settings.llm_enabled,
    }


REINDEX_BATCH = 200


@router.post("/llm/reindex")
async def reindex_embeddings(session: Session, limit: int | None = None) -> dict[str, Any]:
    """Recompute embeddings - needed after installing Ollama, since vectors
    produced by the local fallback are not comparable to model vectors.

    Every row is recomputed, in batches; `limit` caps the rows per table.
    """
    import sqlalchemy as sa

    from dropkeep.core.models import Listing, Offer, Product
    from dropkeep.llm.embeddings import embed_texts

    updated = 0
    for model, text_attr in ((Product, "title"), (Offer, "title"), (Listing, "title")):
        last_id, remaining = 0, limit
        while remaining is None or remaining > 0:
            batch = min(REINDEX_BATCH, remaining) if remaining is not None else REINDEX_BATCH
            query = sa.select(model).where(model.id > last_id).order_by(model.id).limit(batch)
            rows = list((await session.execute(query)).scalars())
            if not rows:
                break
            blobs, _ = await embed_texts([getattr(row, text_attr) or "" for row in rows])
            for row, blob in zip(rows, blobs, strict=True):
                row.embedding = blob
            last_id = rows[-1].id
            updated += len(rows)
            if remaining is not None:
                remaining -= len(rows)
            await session.commit()
    return {"updated": updated}


@router.post("/maintenance/housekeeping")
async def run_housekeeping() -> dict[str, Any]:
    from dropkeep.tasks.runner import housekeeping

    return await housekeeping()


@router.post("/maintenance/backup")
async def run_backup() -> dict[str, Any]:
    from dropkeep.tasks.runner import backup_database

    path = await backup_database()
    return {"backup": path}
