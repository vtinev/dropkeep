"""The daily digest: one message summarising everything worth knowing."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import sqlalchemy as sa
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from pricewatch.analytics.queries import best_deals
from pricewatch.config import settings
from pricewatch.core.currency import format_money
from pricewatch.core.enums import NotificationStatus, WatchType
from pricewatch.core.models import Notification, Offer, Product, Watch, utcnow
from pricewatch.notify.telegram import (
    _esc,
    _link,
    _short,
    local_now,
    send_message,
    sync_display_currency,
)


async def _watched_product_rows(session: AsyncSession) -> list[dict[str, Any]]:
    """Current best price per watched product, and the change over 24h."""
    watches = list(
        (
            await session.execute(
                sa.select(Watch).where(
                    Watch.enabled.is_(True),
                    Watch.type == WatchType.PRODUCT.value,
                    Watch.include_in_digest.is_(True),
                    Watch.product_id.is_not(None),
                )
            )
        ).scalars()
    )
    if not watches:
        return []

    day_ago = utcnow() - timedelta(hours=24)
    landed = Offer.landed_eur
    rows = []
    for watch in watches:
        product = (
            await session.execute(sa.select(Product).where(Product.id == watch.product_id))
        ).scalar_one_or_none()
        if product is None:
            continue

        best = (
            await session.execute(
                sa.select(landed.label("landed_price"), Offer.url, Offer.source_id)
                .where(
                    Offer.product_id == product.id,
                    Offer.is_active.is_(True),
                    Offer.in_stock.is_(True),
                    Offer.current_price_eur.is_not(None),
                )
                .order_by(landed)
                .limit(1)
            )
        ).first()
        if best is None:
            continue

        # Yesterday's best, for the arrow.
        from pricewatch.core.models import PricePoint

        previous = (
            await session.execute(
                sa.select(sa.func.min(PricePoint.landed_eur))
                .join(Offer, Offer.id == PricePoint.offer_id)
                .where(
                    Offer.product_id == product.id,
                    PricePoint.observed_at < day_ago,
                    PricePoint.price_eur.is_not(None),
                    PricePoint.in_stock.is_(True),
                )
            )
        ).scalar_one_or_none()

        change = None
        if previous and best.landed_price:
            change = round((best.landed_price - previous) / previous * 100, 1)

        rows.append(
            {
                "title": product.title,
                "price": best.landed_price,
                "url": best.url,
                "change_pct": change,
                "target": watch.target_price_eur,
            }
        )
    return rows


async def _new_listings_by_watch(session: AsyncSession, hours: int = 24) -> list[dict[str, Any]]:
    since = utcnow() - timedelta(hours=hours)
    watches = list(
        (
            await session.execute(
                sa.select(Watch).where(
                    Watch.enabled.is_(True),
                    Watch.include_in_digest.is_(True),
                    Watch.type.in_([WatchType.SEARCH.value, WatchType.REAL_ESTATE.value]),
                )
            )
        ).scalars()
    )
    out = []
    for watch in watches:
        notifications = list(
            (
                await session.execute(
                    sa.select(Notification)
                    .where(
                        Notification.watch_id == watch.id,
                        Notification.created_at >= since,
                        Notification.event.in_(["new_listing", "price_drop"]),
                    )
                    .order_by(Notification.created_at.desc())
                    .limit(50)
                )
            ).scalars()
        )
        if not notifications:
            continue
        items = [
            {
                "title": n.payload.get("title"),
                "url": n.payload.get("url"),
                "price_eur": n.payload.get("price_eur"),
                "event": n.event,
                "drop_pct": n.payload.get("drop_pct"),
            }
            for n in notifications
        ]
        out.append({"watch": watch.name, "count": len(items), "items": items[:5]})
    return out


async def build_digest(session: AsyncSession, hours: int = 24) -> tuple[str, bool]:
    """Returns (HTML message, has_content).

    Sections, each only when it has something: products you track, new
    matches per watch, and deals (on things you watch, unless the user asked
    for every deal, and only while deal alerts are on)."""
    await sync_display_currency(session)
    products = await _watched_product_rows(session)
    listings = await _new_listings_by_watch(session, hours)
    deals = []
    if settings.deal_alerts_enabled:
        deals = await best_deals(
            session,
            hours=hours,
            limit=5,
            scope=settings.deal_alerts_scope,
            min_discount=settings.deal_min_discount_pct,
        )

    today = local_now()
    parts: list[str] = [
        "☀️ <b>PriceWatch daily digest</b>",
        f"<i>{today:%A %d %B} · last {hours} hours</i>",
    ]
    has_content = False

    if products:
        has_content = True
        parts += ["", "📦 <b>Products you track</b>"]
        for row in products:
            notes = []
            if row["change_pct"] is not None and abs(row["change_pct"]) >= 0.5:
                arrow = "🔻" if row["change_pct"] < 0 else "🔺"
                notes.append(f"{arrow} {abs(row['change_pct']):.1f}% since yesterday")
            if row["target"] and row["price"] and row["price"] <= row["target"]:
                notes.append(f"🎯 under your {format_money(row['target'])} target")
            title = _link(row["url"], _esc(_short(row["title"], 70)))
            line = f"• {title}\n   <b>{format_money(row['price'])}</b>"
            if notes:
                line += "  ·  " + "  ·  ".join(notes)
            parts.append(line)

    if listings:
        has_content = True
        parts += ["", "🔔 <b>New matches</b>"]
        for group in listings:
            count = group["count"]
            parts.append(
                f"<b>{_esc(_short(group['watch'], 50))}</b>  ·  {count}{'+' if count >= 50 else ''} new"
            )
            for item in group["items"]:
                marker = "📉 " if item["event"] == "price_drop" else ""
                title = _link(item["url"], _esc(_short(item["title"], 60)))
                parts.append(f"   • {marker}{title}  -  <b>{format_money(item['price_eur'])}</b>")
            if count > len(group["items"]):
                parts.append(f"   <i>…and {count - len(group['items'])} more</i>")

    if deals:
        has_content = True
        heading = (
            "🔥 <b>Deals on things you watch</b>"
            if settings.deal_alerts_scope == "interests"
            else "🔥 <b>Best deals</b>"
        )
        parts += ["", heading]
        for deal in deals:
            title = _link(deal["url"], _esc(_short(deal["title"], 70)))
            usual = (
                "comparable listings" if deal.get("metric") == "price_per_m2" else "its usual price"
            )
            where = f"  ·  {_esc(deal['source_name'])}" if deal.get("source_name") else ""
            parts.append(
                f"• {title}\n   <b>{format_money(deal['price_eur'])}</b>  ·  "
                f"{deal['discount_pct']:.0f}% below {usual}{where}"
            )

    if not has_content:
        parts += ["", "Nothing new in the last 24 hours."]

    return "\n".join(parts), has_content


async def send_digest(session: AsyncSession, force: bool = False) -> bool:
    """Build and send the digest, then release any notifications that were held
    back by quiet hours so nothing is silently dropped."""
    text, has_content = await build_digest(session)
    if not has_content and not force:
        logger.info("Digest skipped: nothing to report")
        return False

    ok = await send_message(session, text)
    if ok:
        await session.execute(
            sa.update(Notification)
            .where(Notification.status == NotificationStatus.SUPPRESSED.value)
            .values(status=NotificationStatus.SENT.value, sent_at=utcnow())
        )
        await session.flush()
    return ok


async def watch_summary_text(session: AsyncSession) -> str:
    """Used by the bot's /list command."""
    await sync_display_currency(session)
    watches = list(
        (await session.execute(sa.select(Watch).order_by(Watch.type, Watch.name))).scalars()
    )
    if not watches:
        return "No watches yet. Send me a product URL or use /watch <query> to create one."

    icons = {"product": "📦", "search": "🔍", "real_estate": "🏠"}
    lines = ["<b>Your watches</b>"]
    for watch in watches:
        status = "" if watch.enabled else " <i>(disabled)</i>"
        if watch.is_muted:
            status = " 🔕"
        extra = ""
        if watch.type == WatchType.PRODUCT.value and watch.target_price_eur:
            extra = f" - target {format_money(watch.target_price_eur)}"
        elif watch.query:
            extra = f" - “{_esc(watch.query)}”"
        lines.append(f"{icons.get(watch.type, '•')} <b>{_esc(watch.name)}</b>{extra}{status}")
    return "\n".join(lines)
