"""Telegram delivery: message formatting and the outbox flush loop."""

from __future__ import annotations

import html
from datetime import UTC, datetime, time, timedelta
from typing import Any

import sqlalchemy as sa
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from pricewatch.config import settings
from pricewatch.core.enums import NotificationStatus
from pricewatch.core.models import Notification, Setting, Source, Watch, utcnow

MAX_ATTEMPTS = 5
_SOURCE_NAMES: dict[int, str] = {}


# --------------------------------------------------------------------------
# Runtime settings (DB overrides .env so the UI can change them live)
# --------------------------------------------------------------------------
async def get_setting(session: AsyncSession, key: str, default: Any = None) -> Any:
    row = (await session.execute(sa.select(Setting).where(Setting.key == key))).scalar_one_or_none()
    return row.value.get("value", default) if row and isinstance(row.value, dict) else default


async def set_setting(session: AsyncSession, key: str, value: Any) -> None:
    row = (await session.execute(sa.select(Setting).where(Setting.key == key))).scalar_one_or_none()
    if row is None:
        session.add(Setting(key=key, value={"value": value}))
    else:
        row.value = {"value": value}
    await session.flush()


async def chat_id(session: AsyncSession) -> str | None:
    return await get_setting(session, "telegram_chat_id", settings.telegram_chat_id or None)


async def bot_token(session: AsyncSession) -> str | None:
    return await get_setting(session, "telegram_bot_token", settings.telegram_bot_token or None)


# --------------------------------------------------------------------------
# Quiet hours
# --------------------------------------------------------------------------
def in_quiet_hours(now: datetime | None = None, start: int | None = None, end: int | None = None) -> bool:
    now = now or datetime.now()
    start = settings.quiet_hours_start if start is None else start
    end = settings.quiet_hours_end if end is None else end
    if start == end:
        return False
    hour = now.hour
    # A window like 22->8 wraps past midnight.
    return hour >= start or hour < end if start > end else start <= hour < end


def next_quiet_end(now: datetime | None = None, end: int | None = None) -> datetime:
    now = now or datetime.now()
    end = settings.quiet_hours_end if end is None else end
    candidate = datetime.combine(now.date(), time(hour=end))
    return candidate if candidate > now else candidate + timedelta(days=1)


# --------------------------------------------------------------------------
# Formatting
# --------------------------------------------------------------------------
def _esc(text: Any) -> str:
    return html.escape(str(text if text is not None else ""), quote=False)


def _money(value: float | None, currency: str = "EUR") -> str:
    if value is None:
        return "—"
    symbol = {"EUR": "€", "BGN": "лв.", "USD": "$", "GBP": "£"}.get(currency, currency)
    formatted = f"{value:,.2f}".replace(",", " ")
    return f"{formatted} {symbol}"


async def source_name(session: AsyncSession, source_id: int | None) -> str:
    if source_id is None:
        return "unknown"
    if source_id not in _SOURCE_NAMES:
        name = (
            await session.execute(sa.select(Source.name).where(Source.id == source_id))
        ).scalar_one_or_none()
        _SOURCE_NAMES[source_id] = name or "unknown"
    return _SOURCE_NAMES[source_id]


async def format_notification(session: AsyncSession, notification: Notification) -> tuple[str, str | None]:
    """Returns (HTML message, image url)."""
    payload = notification.payload or {}
    if notification.event == "promotions":
        from pricewatch.promos.watch import format_promotions

        return format_promotions(payload), None
    if notification.event == "source_health":
        return f"⚙️ <b>PriceWatch</b>\n{payload.get('text') or ''}", None
    site = await source_name(session, payload.get("source_id"))
    title = _esc(payload.get("title") or "(untitled)")
    price_eur = payload.get("price_eur")
    old = payload.get("old_price_eur")
    drop = payload.get("drop_pct")
    url = payload.get("url") or ""

    if notification.event == "new_listing":
        header = "🆕 <b>New listing</b>"
    elif notification.event == "price_drop":
        header = f"📉 <b>Price drop</b> −{drop:.1f}%" if drop else "📉 <b>Price drop</b>"
    elif notification.event == "restock":
        header = "📦 <b>Back in stock</b>"
    else:
        header = "🔔 <b>Update</b>"

    lines = [header, f"<a href=\"{_esc(url)}\">{title}</a>"]

    price_line = f"💶 <b>{_money(price_eur)}</b>"
    original_currency = payload.get("currency")
    if original_currency and original_currency != "EUR" and payload.get("price"):
        price_line += f"  <i>({_money(payload['price'], original_currency)})</i>"
    if old and price_eur and old != price_eur:
        price_line = f"💶 <s>{_money(old)}</s> → <b>{_money(price_eur)}</b>"
    lines.append(price_line)

    details = []
    if payload.get("area_m2"):
        details.append(f"{payload['area_m2']:g} m²")
    if payload.get("rooms"):
        details.append(f"{payload['rooms']} rooms")
    if payload.get("price_per_m2_eur"):
        details.append(f"{_money(payload['price_per_m2_eur'])}/m²")
    if payload.get("location"):
        details.append(_esc(payload["location"]))
    if payload.get("condition") and payload["condition"] not in ("unknown", "new"):
        details.append(_esc(payload["condition"]))
    if details:
        lines.append("📍 " + " · ".join(details))

    lines.append(f"🏷 <i>{_esc(site)}</i>")
    return "\n".join(lines), payload.get("image")


def _keyboard(payload: dict[str, Any], watch_id: int | None):
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    row = []
    if payload.get("url"):
        row.append(InlineKeyboardButton(text="🔗 Open", url=payload["url"]))
    if payload.get("product_id"):
        row.append(
            InlineKeyboardButton(
                text="📊 History", callback_data=f"product:{payload['product_id']}"
            )
        )
    second = []
    if watch_id:
        second.append(InlineKeyboardButton(text="🔕 Mute 24h", callback_data=f"mute:{watch_id}:24"))
        second.append(InlineKeyboardButton(text="🗑 Delete watch", callback_data=f"delwatch:{watch_id}"))
    rows = [r for r in (row, second) if r]
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


# --------------------------------------------------------------------------
# Sending
# --------------------------------------------------------------------------
async def _make_bot(token: str):
    from aiogram import Bot
    from aiogram.client.default import DefaultBotProperties
    from aiogram.enums import ParseMode

    return Bot(token=token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))


async def send_message(
    session: AsyncSession,
    text: str,
    *,
    image: str | None = None,
    keyboard=None,
    target: str | None = None,
) -> bool:
    token = await bot_token(session)
    target = target or await chat_id(session)
    if not token or not target:
        logger.debug("Telegram not configured; message not sent")
        return False

    bot = await _make_bot(token)
    try:
        if image:
            try:
                await bot.send_photo(
                    target, photo=image, caption=text[:1024], reply_markup=keyboard
                )
                return True
            except Exception as exc:
                # Remote images frequently fail (hotlink protection, size); the
                # text is the part that matters, so fall through to it.
                logger.debug("Photo send failed, falling back to text: {}", exc)
        await bot.send_message(
            target, text[:4096], reply_markup=keyboard, disable_web_page_preview=False
        )
        return True
    except Exception as exc:
        logger.warning("Telegram send failed: {}", exc)
        return False
    finally:
        await bot.session.close()


async def flush_outbox(session: AsyncSession, limit: int = 25, respect_quiet: bool = True) -> int:
    """Send pending notifications. Quiet hours hold instant alerts back without
    losing them - they go out when the window ends, or in the digest."""
    if respect_quiet and in_quiet_hours():
        return 0

    pending = list(
        (
            await session.execute(
                sa.select(Notification)
                .where(
                    Notification.status == NotificationStatus.PENDING.value,
                    Notification.attempts < MAX_ATTEMPTS,
                )
                .order_by(Notification.created_at)
                .limit(limit)
            )
        ).scalars()
    )
    if not pending:
        return 0

    sent = 0
    for notification in pending:
        watch = None
        if notification.watch_id:
            watch = (
                await session.execute(sa.select(Watch).where(Watch.id == notification.watch_id))
            ).scalar_one_or_none()
            if watch and (not watch.enabled or watch.is_muted or not watch.notify_instant):
                # Still counts as handled - the digest will carry it.
                notification.status = NotificationStatus.SUPPRESSED.value
                continue

        text, image = await format_notification(session, notification)
        keyboard = _keyboard(notification.payload or {}, notification.watch_id)
        notification.attempts += 1

        if await send_message(session, text, image=image, keyboard=keyboard):
            notification.status = NotificationStatus.SENT.value
            notification.sent_at = utcnow()
            sent += 1
        else:
            notification.error = "send failed"
            if notification.attempts >= MAX_ATTEMPTS:
                notification.status = NotificationStatus.FAILED.value

    await session.flush()
    return sent


async def notify_owner(session: AsyncSession, text: str) -> bool:
    """Operational messages (a source got blocked, an adapter broke)."""
    return await send_message(session, f"⚙️ <b>PriceWatch</b>\n{text}")


def utc_now() -> datetime:
    return datetime.now(UTC)
