"""Regression tests for fixes made while preparing the first public release."""

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pricewatch.api.routers import system
from pricewatch.bot import main as bot
from pricewatch.core.models import Base, Product, Watch


@pytest.fixture
async def session(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'hardening.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as opened:
        yield opened
    await engine.dispose()


class _Callback:
    def __init__(self, data: str, chat_id: int):
        self.data = data
        self.message = SimpleNamespace(chat=SimpleNamespace(id=chat_id))
        self.answers: list[str] = []

    async def answer(self, text: str = "", **_: object) -> None:
        self.answers.append(text)


@pytest.fixture
def paired_bot(session, monkeypatch):
    """Run the bot handlers against the test database, paired with chat 111."""

    @asynccontextmanager
    async def scope():
        yield session
        await session.commit()

    async def get_setting(_session, key, default=None):
        return "111" if key == "telegram_chat_id" else default

    monkeypatch.setattr(bot, "session_scope", scope)
    monkeypatch.setattr(bot, "get_setting", get_setting)


async def test_buttons_from_an_unpaired_chat_change_nothing(session, paired_bot):
    watch = Watch(type="product", name="GPU")
    session.add(watch)
    await session.commit()

    stranger = _Callback(f"delwatch:{watch.id}", chat_id=999)
    await bot.on_delete(stranger)
    assert await session.get(Watch, watch.id) is not None
    assert stranger.answers == ["This chat is not paired with PriceWatch."]

    await bot.on_pause(_Callback(f"pause:{watch.id}", chat_id=999))
    await bot.on_mute(_Callback(f"mute:{watch.id}:24", chat_id=999))
    await session.refresh(watch)
    assert watch.enabled and watch.muted_until is None


async def test_buttons_from_the_paired_chat_still_work(session, paired_bot):
    watch = Watch(type="product", name="GPU")
    session.add(watch)
    await session.commit()

    await bot.on_mute(_Callback(f"mute:{watch.id}:24", chat_id=111))
    await session.refresh(watch)
    assert watch.muted_until is not None


async def test_reindex_reaches_rows_beyond_the_first_batch(session, monkeypatch):
    from pricewatch.llm import embeddings

    async def embed_texts(texts):
        return [b"model"] * len(texts), True

    monkeypatch.setattr(embeddings, "embed_texts", embed_texts)
    monkeypatch.setattr(system, "REINDEX_BATCH", 2)
    session.add_all([Product(title=f"Item {index}") for index in range(5)])
    await session.commit()

    assert await system.reindex_embeddings(session) == {"updated": 5}
    stored = (await session.execute(sa.select(Product.embedding))).scalars().all()
    assert stored == [b"model"] * 5

    assert await system.reindex_embeddings(session, limit=3) == {"updated": 3}
