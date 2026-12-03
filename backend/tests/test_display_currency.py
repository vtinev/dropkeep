"""People see and type amounts in the currency they chose, not the internal base."""

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pricewatch.api.routers import regional
from pricewatch.core import currency
from pricewatch.core.models import Base
from pricewatch.llm.extraction import parse_query_regex
from pricewatch.notify import telegram


@pytest.fixture
async def session(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'currency.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as opened:
        yield opened
    await engine.dispose()


async def test_saved_currency_drives_messages_and_typed_amounts(session):
    saved = await regional.update(
        session, regional.Preferences(locale="en-US", timezone="UTC", currency="USD")
    )
    assert saved["currency"] == "USD"
    assert saved["rate"] == 1.25
    assert {"EUR", "USD", "GBP"} <= set(saved["currencies"])

    # Stored base amounts are shown converted; a foreign original keeps its own symbol.
    assert currency.format_money(100) == "125.00\u00a0$"
    line = telegram._price_line({"price_eur": 100, "price": 80, "currency": "GBP"})
    assert "125.00\u00a0$" in line and "80.00\u00a0£" in line
    assert "(" not in telegram._price_line({"price_eur": 100, "price": 125, "currency": "USD"})

    # "under 250" in a bot search means 250 of the chosen currency.
    _, filters = parse_query_regex("laptop under 250")
    assert filters.max_price_eur == 200
    _, explicit = parse_query_regex("laptop under 250 eur")
    assert explicit.max_price_eur == 250


async def test_stored_currency_is_restored_for_a_new_process(session):
    await regional.update(
        session, regional.Preferences(locale="en-GB", timezone="UTC", currency="GBP")
    )
    currency.set_display_currency(None)
    await telegram.sync_display_currency(session)
    assert currency.display_currency() == "GBP"
    assert currency.format_money(100) == "80.00\u00a0£"


async def test_currency_without_a_rate_is_refused(session):
    from fastapi import HTTPException

    with pytest.raises(HTTPException):
        await regional.update(
            session, regional.Preferences(locale="en-GB", timezone="UTC", currency="XAU")
        )


async def test_setup_wizard_shows_once_on_an_empty_installation(session):
    assert (await regional.preferences(session))["setup_complete"] is False
    assert (await regional.finish_setup(session))["setup_complete"] is True
