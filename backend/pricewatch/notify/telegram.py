"""Telegram delivery: message formatting and the outbox flush loop.

Messages use Telegram's HTML mode. Every alert has the same shape: a header
line saying what happened and for which watch, a blank line, then the item
(title link, price, details, store). When one watch produces several alerts at
once they are sent as a single numbered list instead of a burst of messages.
"""

from __future__ import annotations

import asyncio
import html
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from pricewatch.config import settings
from pricewatch.core import currency
from pricewatch.core.currency import format_money
from pricewatch.core.enums import NotificationStatus
from pricewatch.core.models import Notification, Setting, Source, Watch, utcnow

MAX_ATTEMPTS = 5
MESSAGE_LIMIT = 4096
CAPTION_LIMIT = 1024
# This many alerts for one watch in one flush become one grouped message.
GROUP_MIN = 3
GROUP_MAX_ITEMS = 15
GROUPABLE_EVENTS = {"new_listing", "new_offer", "price_drop", "restock"}
_SOURCE_NAMES: dict[int, str] = {}

WATCH_ICONS = {"real_estate": "🏠", "search": "🔍", "product": "📦", "promotion": "🏷"}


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


async def sync_display_currency(session: AsyncSession) -> None:
    """Make message formatting follow the stored display currency."""
    code = await get_setting(session, "display_currency", currency.BASE_CURRENCY)
    if code == currency.BASE_CURRENCY:
        currency.set_display_currency(code)
        return
    rates = await asyncio.to_thread(currency.get_rates)
    currency.set_display_currency(code, rates.get(code))


async def chat_id(session: AsyncSession) -> str | None:
    return await get_setting(session, "telegram_chat_id", settings.telegram_chat_id or None)


async def bot_token(session: AsyncSession) -> str | None:
    return await get_setting(session, "telegram_bot_token", settings.telegram_bot_token or None)


# --------------------------------------------------------------------------
# Quiet hours (in the user's own zone, not the container's UTC)
# --------------------------------------------------------------------------
def local_now() -> datetime:
    try:
        return datetime.now(ZoneInfo(settings.timezone))
    except (KeyError, ValueError):  # an invalid zone name must not stop alerts
        return datetime.now()


def in_quiet_hours(
    now: datetime | None = None, start: int | None = None, end: int | None = None
) -> bool:
    now = now or local_now()
    start = settings.quiet_hours_start if start is None else start
    end = settings.quiet_hours_end if end is None else end
    if start == end:
        return False
    hour = now.hour
    # A window like 22->8 wraps past midnight.
    return hour >= start or hour < end if start > end else start <= hour < end


# --------------------------------------------------------------------------
# Formatting helpers
# --------------------------------------------------------------------------
def _esc(text: Any) -> str:
    return html.escape(str(text if text is not None else ""), quote=False)


def _attr(text: Any) -> str:
    return html.escape(str(text if text is not None else ""), quote=True)


def _short(text: Any, limit: int) -> str:
    value = " ".join(str(text or "").split())
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def _link(url: str | None, text: str) -> str:
    return f'<a href="{_attr(url)}">{text}</a>' if url else text


def _num(value: float) -> str:
    return f"{value:g}"


def watch_link(watch_id: int | None = None) -> str | None:
    """Deep link into the web app, when its public address is configured."""
    base = (settings.public_url or "").rstrip("/")
    if not base:
        return None
    return f"{base}/watches" if watch_id is None else f"{base}/watches?watch={watch_id}"


async def source_name(session: AsyncSession, source_id: int | None) -> str:
    if source_id is None:
        return ""
    if source_id not in _SOURCE_NAMES:
        name = (
            await session.execute(sa.select(Source.name).where(Source.id == source_id))
        ).scalar_one_or_none()
        _SOURCE_NAMES[source_id] = name or ""
    return _SOURCE_NAMES[source_id]


def _watch_type(payload: dict[str, Any]) -> str:
    return ((payload.get("reason") or {}).get("type")) or payload.get("kind") or ""


def _event_label(event: str, payload: dict[str, Any]) -> str:
    drop = payload.get("drop_pct")
    if event == "price_drop":
        return f"📉 <b>Price drop −{drop:.0f}%</b>" if drop else "📉 <b>Price drop</b>"
    if event == "restock":
        return "✅ <b>Back in stock</b>"
    if event == "new_offer":
        return "🆕 <b>New offer</b>"
    if event == "new_listing":
        icon = "🏠" if _watch_type(payload) == "real_estate" else "🆕"
        return f"{icon} <b>New listing</b>"
    return "🔔 <b>Update</b>"


def _price_line(payload: dict[str, Any]) -> str:
    price = payload.get("price_eur")
    old = payload.get("old_price_eur")
    if old and price and old > price:
        line = f"<s>{format_money(old)}</s> → <b>{format_money(price)}</b>  (−{format_money(old - price)})"
    else:
        line = f"<b>{format_money(price)}</b>"
        original = payload.get("currency")
        if original and original != currency.display_currency() and payload.get("price"):
            line += f"  <i>({format_money(payload['price'], original)})</i>"
    if payload.get("price_per_m2_eur"):
        line += f"  ·  {format_money(payload['price_per_m2_eur'])}/m²"
    return line


def _specs(payload: dict[str, Any]) -> list[str]:
    bits = []
    if payload.get("area_m2"):
        bits.append(f"{_num(payload['area_m2'])} m²")
    if payload.get("rooms"):
        rooms = payload["rooms"]
        bits.append(f"{rooms} room{'s' if rooms != 1 else ''}")
    condition = payload.get("condition")
    if condition and condition not in ("unknown", "new"):
        bits.append(_esc(condition))
    return bits


def _target_hit(payload: dict[str, Any]) -> float | None:
    target = (payload.get("reason") or {}).get("target_price_eur")
    price = payload.get("price_eur")
    return target if target and price is not None and price <= target else None


def _auction_line(auction: dict) -> str:
    """Court sale: the price is the starting bid; say when bidding runs."""
    parts = ["Court auction, starting price"]
    start, end = auction.get("bidding_from"), auction.get("bidding_to")
    if start and end:
        parts.append(f"bids {start[8:10]}.{start[5:7]}-{end[8:10]}.{end[5:7]}")
    if auction.get("partial_share"):
        parts.append(f"only a {_esc(auction['partial_share'])} share")
    return "  ·  ".join(parts)


async def format_notification(
    session: AsyncSession, notification: Notification
) -> tuple[str, str | None]:
    """Returns (HTML message, image url) for one alert."""
    payload = notification.payload or {}
    if notification.event == "promotions":
        from pricewatch.promos.watch import format_promotions

        return format_promotions(payload), None
    if notification.event == "source_health":
        return f"⚙️ <b>PriceWatch</b>\n\n{payload.get('text') or ''}", None

    site = await source_name(session, payload.get("source_id"))
    header = _event_label(notification.event, payload)
    if payload.get("watch_name"):
        header += f"  ·  <i>{_esc(_short(payload['watch_name'], 40))}</i>"

    lines = [
        header,
        "",
        f"<b>{_link(payload.get('url'), _esc(_short(payload.get('title') or '(untitled)', 120)))}</b>",
    ]
    lines.append(f"💶 {_price_line(payload)}")
    if specs := _specs(payload):
        lines.append("📐 " + "  ·  ".join(specs))
    if payload.get("location"):
        lines.append(f"📍 {_esc(_short(payload['location'], 80))}")
    if (auction := payload.get("auction")) is not None:
        lines.append(f"⚖️ {_auction_line(auction)}")
    if target := _target_hit(payload):
        lines.append(f"🎯 At or below your target of {format_money(target)}")
    if payload.get("in_stock") is False:
        lines.append("⚠️ Currently out of stock")
    store = [s for s in (_esc(site), _esc(payload.get("seller") or "")) if s]
    if store:
        lines.append("🏷 " + "  ·  ".join(store))
    return "\n".join(lines), payload.get("image")


def format_group(
    watch_name: str, watch_type: str, notifications: list[Notification], sites: dict[int, str]
) -> str:
    """One numbered message for several alerts of the same watch."""
    counts: dict[str, int] = {}
    for notification in notifications:
        counts[notification.event] = counts.get(notification.event, 0) + 1
    labels = {
        "new_listing": ("new listing", "new listings"),
        "new_offer": ("new offer", "new offers"),
        "price_drop": ("price drop", "price drops"),
        "restock": ("back in stock", "back in stock"),
    }
    summary = "  ·  ".join(
        f"{count} {labels.get(event, (event, event))[count != 1]}"
        for event, count in counts.items()
    )
    icon = WATCH_ICONS.get(watch_type, "🔔")
    head = f"{icon} <b>{_esc(_short(watch_name, 60))}</b>\n{summary}"
    parts = [head, ""]
    used = len(head) + 1
    shown = 0
    for notification in notifications[:GROUP_MAX_ITEMS]:
        payload = notification.payload or {}
        title = _link(payload.get("url"), _esc(_short(payload.get("title") or "(untitled)", 80)))
        marker = {"price_drop": "📉 ", "restock": "✅ "}.get(notification.event, "")
        price = payload.get("price_eur")
        old = payload.get("old_price_eur")
        price_text = (
            f"<s>{format_money(old)}</s> <b>{format_money(price)}</b>"
            if notification.event == "price_drop" and old and price
            else f"<b>{format_money(price)}</b>"
        )
        details = [price_text, *_specs(payload)]
        if payload.get("price_per_m2_eur"):
            details.append(f"{format_money(payload['price_per_m2_eur'])}/m²")
        where = [
            part
            for part in (
                _esc(_short(payload.get("location") or "", 40)),
                _esc(sites.get(payload.get("source_id"), "")),
            )
            if part
        ]
        block = f"{shown + 1}. {marker}{title}\n     " + "  ·  ".join(details)
        if where:
            block += "\n     <i>" + "  ·  ".join(where) + "</i>"
        if used + len(block) + 80 > MESSAGE_LIMIT:
            break
        parts.append(block)
        used += len(block) + 1
        shown += 1
    if len(notifications) > shown:
        parts.append(f"\n<i>…and {len(notifications) - shown} more in PriceWatch</i>")
    return "\n".join(parts)


def _keyboard(payload: dict[str, Any], watch_id: int | None, *, grouped: bool = False):
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    first = []
    if grouped:
        if link := watch_link(watch_id):
            first.append(InlineKeyboardButton(text="🔗 Open in PriceWatch", url=link))
    else:
        if payload.get("url"):
            first.append(InlineKeyboardButton(text="🔗 Open", url=payload["url"]))
        if payload.get("product_id"):
            first.append(
                InlineKeyboardButton(
                    text="📊 History", callback_data=f"product:{payload['product_id']}"
                )
            )
    second = []
    if watch_id:
        second.append(InlineKeyboardButton(text="🔕 Mute 24h", callback_data=f"mute:{watch_id}:24"))
        second.append(InlineKeyboardButton(text="⏸ Pause watch", callback_data=f"pause:{watch_id}"))
    rows = [r for r in (first, second) if r]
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
        if image and len(text) <= CAPTION_LIMIT:
            try:
                await bot.send_photo(target, photo=image, caption=text, reply_markup=keyboard)
                return True
            except Exception as exc:  # noqa: BLE001 - preserve delivery fallback and retries
                # Remote images frequently fail (hotlink protection, size); the
                # text is the part that matters, so fall through to it.
                logger.warning("Photo send failed, falling back to text: {}", exc)
        await bot.send_message(
            target,
            text[:MESSAGE_LIMIT],
            reply_markup=keyboard,
            # A grouped list would otherwise preview only its first link.
            disable_web_page_preview=True,
        )
        return True
    except Exception as exc:  # noqa: BLE001 - preserve delivery fallback and retries
        logger.warning("Telegram send failed: {}", exc)
        return False
    finally:
        await bot.session.close()


def _mark(notification: Notification, ok: bool) -> None:
    if ok:
        notification.status = NotificationStatus.SENT.value
        notification.error = None
        notification.sent_at = utcnow()
    else:
        notification.error = "send failed"
        if notification.attempts >= MAX_ATTEMPTS:
            notification.status = NotificationStatus.FAILED.value


async def flush_outbox(session: AsyncSession, limit: int = 200, respect_quiet: bool = True) -> int:
    """Send pending notifications. Quiet hours hold instant alerts back without
    losing them - they go out when the window ends, or in the digest.

    Returns how many notifications were delivered (a grouped message counts
    every alert it carries)."""
    if respect_quiet and in_quiet_hours():
        return 0
    await sync_display_currency(session)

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

    watches: dict[int, Watch | None] = {}
    deliverable: list[Notification] = []
    for notification in pending:
        if notification.watch_id:
            if notification.watch_id not in watches:
                watches[notification.watch_id] = await session.get(Watch, notification.watch_id)
            watch = watches[notification.watch_id]
            if watch and (not watch.enabled or watch.is_muted or not watch.notify_instant):
                # Still counts as handled - the digest will carry it.
                notification.status = NotificationStatus.SUPPRESSED.value
                continue
        deliverable.append(notification)

    # Several alerts from one watch in the same flush go out as one message.
    by_watch: dict[int, list[Notification]] = {}
    for notification in deliverable:
        if notification.watch_id and notification.event in GROUPABLE_EVENTS:
            by_watch.setdefault(notification.watch_id, []).append(notification)
    grouped = {wid: items for wid, items in by_watch.items() if len(items) >= GROUP_MIN}

    sent = 0
    done_groups: set[int] = set()
    for notification in deliverable:
        group = grouped.get(notification.watch_id or -1)
        if group is not None and notification.event in GROUPABLE_EVENTS:
            if notification.watch_id in done_groups:
                continue
            done_groups.add(notification.watch_id)
            watch = watches.get(notification.watch_id)
            sites = {
                p["source_id"]: await source_name(session, p["source_id"])
                for p in (n.payload or {} for n in group)
                if p.get("source_id") is not None
            }
            name = (
                (watch.name if watch else None)
                or (group[0].payload or {}).get("watch_name")
                or "Watch"
            )
            text = format_group(name, watch.type if watch else "", group, sites)
            for item in group:
                item.attempts += 1
            ok = await send_message(
                session, text, keyboard=_keyboard({}, notification.watch_id, grouped=True)
            )
            for item in group:
                _mark(item, ok)
            sent += len(group) if ok else 0
            continue

        text, image = await format_notification(session, notification)
        keyboard = _keyboard(notification.payload or {}, notification.watch_id)
        notification.attempts += 1
        ok = await send_message(session, text, image=image, keyboard=keyboard)
        _mark(notification, ok)
        sent += 1 if ok else 0

    await session.flush()
    return sent


async def notify_owner(session: AsyncSession, text: str) -> bool:
    """Operational messages (a source got blocked, an adapter broke)."""
    return await send_message(session, f"⚙️ <b>PriceWatch</b>\n\n{text}")
