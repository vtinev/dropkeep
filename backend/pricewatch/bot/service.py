"""Hot-reloadable Telegram polling service hosted by ``pricewatch serve``."""

from __future__ import annotations

import asyncio
from contextlib import suppress

from loguru import logger

from pricewatch.config import settings
from pricewatch.core.db import session_scope
from pricewatch.notify.telegram import get_setting


async def _configured_token() -> str:
    async with session_scope() as session:
        return str(
            await get_setting(session, "telegram_bot_token", settings.telegram_bot_token) or ""
        )


async def run_service(stop: asyncio.Event) -> None:
    """Start/restart polling whenever the token in Settings changes."""
    from pricewatch.bot.main import run_bot_with_token

    current = ""
    polling: asyncio.Task | None = None
    while not stop.is_set():
        token = await _configured_token()
        if token != current or (polling is not None and polling.done()):
            if polling is not None:
                if not polling.done():
                    polling.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await polling
            current = token
            polling = asyncio.create_task(run_bot_with_token(token)) if token else None
            if token:
                logger.info("Telegram configuration detected; polling enabled")

        with suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=2)

    if polling is not None:
        polling.cancel()
        with suppress(asyncio.CancelledError):
            await polling
