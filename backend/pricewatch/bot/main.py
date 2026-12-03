"""Telegram bot (aiogram, long polling).

Long polling rather than webhooks because this runs on a home machine with no
public hostname or TLS certificate.
"""

from __future__ import annotations

import secrets
from datetime import timedelta

import sqlalchemy as sa
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, Message
from loguru import logger

from pricewatch.core.currency import format_money
from pricewatch.core.db import session_scope
from pricewatch.core.enums import SourceKind, WatchType
from pricewatch.core.models import Product, Source, Watch, utcnow
from pricewatch.notify.digest import send_digest, watch_summary_text
from pricewatch.notify.telegram import _esc, get_setting, set_setting, sync_display_currency

dp = Dispatcher()

HELP = """<b>PriceWatch</b>

/watch &lt;url or query&gt; - track a product URL, or watch a search
/list - your watches
/price &lt;query&gt; - search every source right now
/digest - send today's digest
/mute &lt;hours&gt; - silence all alerts for a while
/unmute - resume alerts
/status - what the system is doing

You can also just paste a product URL."""


async def _authorised(message: Message) -> bool:
    """Only the paired chat may talk to this bot."""
    async with session_scope() as session:
        chat = await get_setting(session, "telegram_chat_id")
        # Every handler passes through here, so replies use the chosen currency.
        await sync_display_currency(session)
    return bool(chat) and str(message.chat.id) == str(chat)


async def _authorised_callback(callback: CallbackQuery) -> bool:
    """Buttons stay on old messages, so check the chat again when one is pressed."""
    if callback.message is not None and await _authorised(callback.message):
        return True
    await callback.answer("This chat is not paired with PriceWatch.", show_alert=True)
    return False


@dp.message(CommandStart())
async def cmd_start(message: Message) -> None:
    parts = (message.text or "").split(maxsplit=1)
    supplied = parts[1].strip() if len(parts) > 1 else ""

    async with session_scope() as session:
        existing = await get_setting(session, "telegram_chat_id")
        if existing and str(existing) == str(message.chat.id):
            await message.answer(f"Already paired. \n\n{HELP}")
            return

        expected = await get_setting(session, "telegram_pairing_code")
        if not expected:
            await message.answer(
                "No pairing code is active. Open PriceWatch → Settings → "
                "“Pair Telegram” to generate one."
            )
            return
        if not secrets.compare_digest(supplied.encode(), str(expected).encode()):
            await message.answer(
                "That pairing code is not valid. Generate a fresh one in Settings."
            )
            return

        await set_setting(session, "telegram_chat_id", str(message.chat.id))
        await set_setting(session, "telegram_pairing_code", "")

    await message.answer(f"✅ Paired.\n\n{HELP}")


@dp.message(Command("help"))
async def cmd_help(message: Message) -> None:
    if not await _authorised(message):
        return
    await message.answer(HELP)


@dp.message(Command("list"))
async def cmd_list(message: Message) -> None:
    if not await _authorised(message):
        return
    async with session_scope() as session:
        await message.answer(await watch_summary_text(session))


@dp.message(Command("digest"))
async def cmd_digest(message: Message) -> None:
    if not await _authorised(message):
        return
    async with session_scope() as session:
        sent = await send_digest(session, force=True)
    if not sent:
        await message.answer("Could not send the digest - check the bot configuration.")


@dp.message(Command("mute"))
async def cmd_mute(message: Message) -> None:
    if not await _authorised(message):
        return
    parts = (message.text or "").split()
    hours = 24
    if len(parts) > 1:
        raw = parts[1].rstrip("hч")
        if raw.isdigit():
            hours = int(raw)
    async with session_scope() as session:
        await session.execute(
            sa.update(Watch).values(muted_until=utcnow() + timedelta(hours=hours))
        )
    await message.answer(f"🔕 Muted all watches for {hours}h.")


@dp.message(Command("unmute"))
async def cmd_unmute(message: Message) -> None:
    if not await _authorised(message):
        return
    async with session_scope() as session:
        await session.execute(sa.update(Watch).values(muted_until=None))
    await message.answer("🔔 Alerts resumed.")


@dp.message(Command("status"))
async def cmd_status(message: Message) -> None:
    if not await _authorised(message):
        return
    from pricewatch.analytics.queries import overview
    from pricewatch.llm.embeddings import describe_backend

    async with session_scope() as session:
        stats = await overview(session)
    llm_info = await describe_backend()
    await message.answer(
        f"<b>Status</b>\n"
        f"Products: {stats['products']} · Offers: {stats['offers']}\n"
        f"Listings: {stats['listings']} (property: {stats['real_estate']})\n"
        f"New in 24h: {stats['new_last_24h']}\n"
        f"Sources enabled: {stats['sources_enabled']}"
        + (
            f" · ⚠️ {stats['sources_attention']} need attention"
            if stats["sources_attention"]
            else ""
        )
        + f"\nLLM: {'on (' + str(llm_info['embed_model']) + ')' if llm_info['ollama_available'] else 'off - using fallbacks'}"
    )


@dp.message(Command("price"))
async def cmd_price(message: Message) -> None:
    if not await _authorised(message):
        return
    query = (message.text or "").split(maxsplit=1)
    if len(query) < 2:
        await message.answer("Usage: /price &lt;what you are looking for&gt;")
        return

    await message.answer("🔎 Searching…")
    from pricewatch.llm.extraction import parse_query
    from pricewatch.tasks.runner import federated_search

    parsed, filters = await parse_query(query[1])
    filters.limit = 5
    filters.max_pages = 1
    outcome = await federated_search(parsed, filters)
    results = outcome["results"]
    if not results:
        await message.answer("Nothing found.")
        return

    lines = [f"<b>Top results for “{_esc(parsed)}”</b>"]
    for result in results[:5]:
        lines.append(
            f'• <a href="{_esc(result.url)}">{_esc(result.title[:60])}</a>\n'
            f"  <b>{format_money(result.price_eur)}</b> - <i>{_esc(result.source_name)}</i>"
        )
    await message.answer("\n".join(lines), disable_web_page_preview=True)


@dp.message(Command("watch"))
async def cmd_watch(message: Message) -> None:
    if not await _authorised(message):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("Usage: /watch &lt;product url&gt; or /watch &lt;search terms&gt;")
        return
    await _create_watch(message, parts[1].strip())


@dp.message(F.text.startswith("http"))
async def on_url(message: Message) -> None:
    """Pasting a URL is the fastest way to start tracking something."""
    if not await _authorised(message):
        return
    await _create_watch(message, (message.text or "").strip())


async def _create_watch(message: Message, target: str) -> None:
    if target.startswith("http"):
        await _watch_url(message, target)
    else:
        await _watch_query(message, target)


async def _watch_url(message: Message, url: str) -> None:
    from pricewatch.adapters.base import adapter_for_url
    from pricewatch.llm.matching import match_offer
    from pricewatch.scraping import pipeline

    adapter = adapter_for_url(url)
    if adapter is None:
        await message.answer("I have no adapter for that site yet.")
        return

    await message.answer("⏳ Fetching…")
    try:
        item = await adapter.suggest_from_url(url)
    except Exception as exc:  # noqa: BLE001 - report a store failure to the chat
        logger.exception("suggest_from_url failed")
        await message.answer(f"Could not read that page: {_esc(exc)}")
        return
    if item is None:
        await message.answer("Could not read that page.")
        return

    async with session_scope() as session:
        source = (
            await session.execute(sa.select(Source).where(Source.slug == adapter.slug))
        ).scalar_one_or_none()
        if source is None:
            await message.answer("That source is not registered.")
            return

        stats = await pipeline.ingest(session, source, [item], adapter.listing_kind)
        if adapter.listing_kind is not None:
            await message.answer(
                f"Saved <b>{_esc(item.title[:60])}</b> at {format_money(item.price, item.currency)} - "
                "classifieds are one-off items, so use /watch &lt;terms&gt; to be told about "
                "similar ones."
            )
            return

        offer_id = next((e.offer_id for e in stats.events if e.offer_id), None)
        if offer_id is None:
            from pricewatch.core.models import Offer

            offer_id = (
                await session.execute(
                    sa.select(Offer.id).where(
                        Offer.source_id == source.id, Offer.external_id == item.external_id
                    )
                )
            ).scalar_one_or_none()
        if offer_id is None:
            await message.answer("Could not store that offer.")
            return

        from pricewatch.core.models import Offer

        offer = await session.get(Offer, offer_id)
        if offer.product_id is None:
            await match_offer(session, offer)

        product = await session.get(Product, offer.product_id)
        existing = (
            await session.execute(
                sa.select(Watch).where(
                    Watch.type == WatchType.PRODUCT.value, Watch.product_id == product.id
                )
            )
        ).scalar_one_or_none()
        if existing:
            await message.answer(f"Already watching <b>{_esc(product.title[:60])}</b>.")
            return

        session.add(
            Watch(
                type=WatchType.PRODUCT.value,
                name=product.title[:120],
                product_id=product.id,
                notify_on="any_drop",
            )
        )
        price = offer.landed_eur

    await message.answer(
        f"📦 Now watching <b>{_esc(product.title[:60])}</b>\n"
        f"Current price: <b>{format_money(price)}</b>\n"
        f"You will be told when it drops."
    )


async def _watch_query(message: Message, text: str) -> None:
    from pricewatch.llm.extraction import parse_query
    from pricewatch.watches.engine import backfill_watch

    query, filters = await parse_query(text)
    criteria = filters.model_dump(exclude_none=True, mode="json")
    criteria.pop("limit", None)
    criteria.pop("max_pages", None)

    async with session_scope() as session:
        marketplace_ids = list(
            (
                await session.execute(
                    sa.select(Source.id).where(
                        Source.enabled.is_(True), Source.kind == SourceKind.MARKETPLACE.value
                    )
                )
            ).scalars()
        )
        watch = Watch(
            type=WatchType.SEARCH.value,
            name=query[:120],
            query=query,
            criteria=criteria,
            source_ids=marketplace_ids,
            check_interval_minutes=45,
        )
        session.add(watch)
        await session.flush()
        backfilled = await backfill_watch(session, watch)
        watch_id = watch.id

    limits = []
    if filters.max_price_eur:
        limits.append(f"under {format_money(filters.max_price_eur)}")
    if filters.condition:
        limits.append(filters.condition.value)
    suffix = f" ({', '.join(limits)})" if limits else ""

    await message.answer(
        f"🔍 Watching <b>{_esc(query)}</b>{suffix}\n"
        f"I will tell you when a new matching listing appears."
        + (
            f"\nFound {backfilled} already-stored matches - sending those now."
            if backfilled
            else ""
        )
    )

    from pricewatch.tasks.runner import run_watch, spawn_background

    spawn_background(run_watch(watch_id), name=f"watch-{watch_id}")


# --------------------------------------------------------------------------
# Inline buttons
# --------------------------------------------------------------------------
@dp.callback_query(F.data.startswith("mute:"))
async def on_mute(callback: CallbackQuery) -> None:
    if not await _authorised_callback(callback):
        return
    _, watch_id, hours = callback.data.split(":")
    async with session_scope() as session:
        watch = await session.get(Watch, int(watch_id))
        if watch:
            watch.muted_until = utcnow() + timedelta(hours=int(hours))
    await callback.answer(f"Muted for {hours}h")


@dp.callback_query(F.data.startswith("pause:"))
async def on_pause(callback: CallbackQuery) -> None:
    if not await _authorised_callback(callback):
        return
    _, watch_id = callback.data.split(":")
    async with session_scope() as session:
        watch = await session.get(Watch, int(watch_id))
        if watch:
            watch.enabled = False
    if watch:
        from pricewatch.tasks.scheduler import sync_watch_jobs_if_running

        await sync_watch_jobs_if_running()
    await callback.answer(
        "Watch paused - turn it back on under Watches" if watch else "That watch no longer exists"
    )


# Kept for buttons on messages sent before "Pause" replaced "Delete".
@dp.callback_query(F.data.startswith("delwatch:"))
async def on_delete(callback: CallbackQuery) -> None:
    if not await _authorised_callback(callback):
        return
    _, watch_id = callback.data.split(":")
    async with session_scope() as session:
        watch = await session.get(Watch, int(watch_id))
        if watch:
            await session.delete(watch)
    await callback.answer("Watch deleted")


@dp.callback_query(F.data.startswith("product:"))
async def on_product(callback: CallbackQuery) -> None:
    if not await _authorised_callback(callback):
        return
    _, product_id = callback.data.split(":")
    from pricewatch.analytics.queries import product_history

    async with session_scope() as session:
        history = await product_history(session, int(product_id), "3m")
    stats = history.get("stats") or {}
    if not stats.get("points"):
        await callback.answer("No price history yet", show_alert=True)
        return
    await callback.answer(
        f"Last 3 months - low {format_money(stats['min'])} · high {format_money(stats['max'])} · "
        f"median {format_money(stats['median'])}",
        show_alert=True,
    )


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------
async def run_bot_with_token(token: str) -> None:
    """Poll Telegram with an already-resolved token."""
    bot = Bot(token=token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    logger.info("Telegram bot starting (long polling)")
    try:
        await dp.start_polling(bot, handle_signals=False)
    finally:
        await bot.session.close()


async def run_bot() -> None:
    from pricewatch.config import settings

    async with session_scope() as session:
        token = await get_setting(session, "telegram_bot_token", settings.telegram_bot_token)
    if not token:
        logger.error(
            "No Telegram bot token. Set PW_TELEGRAM_BOT_TOKEN in .env, or store it in Settings."
        )
        return
    await run_bot_with_token(token)
