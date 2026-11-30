"""Pins what a source run records: run status, source health, cooldown and results."""

from contextlib import asynccontextmanager

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import pricewatch.notify.telegram as telegram
import pricewatch.tasks.runner as runner
from pricewatch.adapters.base import BaseAdapter, SourceSpec
from pricewatch.config import settings
from pricewatch.core.enums import SourceKind
from pricewatch.core.models import Base, ScrapeRun, Source
from pricewatch.core.schemas import RawItem


class FakeAdapter(BaseAdapter):
    spec = SourceSpec(
        slug="fake", name="Fake", kind=SourceKind.RETAILER, base_url="https://fake.example"
    )


ITEM = RawItem(external_id="1", title="Desk lamp", url="https://fake.example/1", price=20)


@pytest.fixture
async def factory(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'run.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    make = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def scope():
        async with make() as session:
            yield session
            await session.commit()

    async with make() as session:
        session.add(
            Source(slug="fake", name="Fake", kind="retailer", base_url="https://fake.example")
        )
        await session.commit()
    adapter = FakeAdapter()
    monkeypatch.setattr(runner, "session_scope", scope)
    monkeypatch.setattr(runner, "get_adapter", lambda slug: adapter if slug == "fake" else None)
    monkeypatch.setattr(settings, "llm_enabled", False)
    yield make, adapter
    await engine.dispose()


def _collect_returns(monkeypatch, items, error=None, degraded=False):
    async def collect(adapter, query, filters, use_search):
        adapter.degraded = degraded
        return list(items), error

    monkeypatch.setattr(runner, "_collect", collect)


async def _state(make):
    async with make() as session:
        source = await session.scalar(sa.select(Source))
        runs = (await session.scalars(sa.select(ScrapeRun).order_by(ScrapeRun.id))).all()
        return source, runs


async def test_successful_run_stores_items_and_records_the_run(factory, monkeypatch):
    make, _ = factory
    _collect_returns(monkeypatch, [ITEM])
    result = await runner.run_source("fake", trigger="manual")
    assert {k: result[k] for k in ("source", "status", "found", "new", "error")} == {
        "source": "fake",
        "status": "ok",
        "found": 1,
        "new": 1,
        "error": None,
    }
    source, runs = await _state(make)
    assert (source.last_status, source.consecutive_blocks, source.needs_attention) == (
        "ok",
        0,
        False,
    )
    assert (runs[-1].status, runs[-1].items_found, runs[-1].items_new) == ("ok", 1, 1)
    assert runs[-1].finished_at is not None


async def test_repeated_blocks_pause_the_source_and_tell_the_owner(factory, monkeypatch):
    make, _ = factory
    messages = []

    async def notify(session, text):
        messages.append(text)
        return True

    monkeypatch.setattr(telegram, "notify_owner", notify)
    _collect_returns(monkeypatch, [], error="Blocked by site")
    for _ in range(settings.block_cooldown_threshold):
        result = await runner.run_source("fake", trigger="manual")
    assert result["status"] == "blocked"
    source, runs = await _state(make)
    assert source.consecutive_blocks == settings.block_cooldown_threshold
    assert source.cooldown_until is not None
    assert runs[-1].errors == ["Blocked by site"]
    assert len(messages) == 1 and "Fake" in messages[0]

    _collect_returns(monkeypatch, [ITEM])
    assert (await runner.run_source("fake", trigger="schedule")) == {"skipped": "cooldown"}
    await runner.run_source("fake", trigger="manual")
    source, _ = await _state(make)
    assert (source.consecutive_blocks, source.cooldown_until) == (0, None)


async def test_errors_and_degraded_runs_are_distinguished(factory, monkeypatch):
    make, _ = factory
    _collect_returns(monkeypatch, [], error="ValueError: bad page")
    assert (await runner.run_source("fake", trigger="manual"))["status"] == "error"
    _collect_returns(monkeypatch, [ITEM], degraded=True)
    result = await runner.run_source("fake", trigger="manual")
    assert (result["status"], result["degraded"]) == ("degraded", True)
    source, _ = await _state(make)
    assert source.needs_attention is True
    _collect_returns(monkeypatch, [])
    assert (await runner.run_source("fake", trigger="manual"))["status"] == "ok"


async def test_disabled_or_unknown_sources_are_not_run(factory, monkeypatch):
    make, _ = factory
    async with make() as session:
        (await session.scalar(sa.select(Source))).enabled = False
        await session.commit()
    assert await runner.run_source("fake", trigger="schedule") == {"skipped": "disabled"}
    assert await runner.run_source("missing") == {"error": "no adapter 'missing'"}
