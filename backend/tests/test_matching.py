import asyncio
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pricewatch.config import settings
from pricewatch.core.db import MIGRATIONS_DIR
from pricewatch.core.enums import MatchVerdict
from pricewatch.core.models import Base, Offer, Product, Source
from pricewatch.llm import matching


async def _database(path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")

    async def create_schema():
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    await asyncio.wait_for(create_schema(), timeout=5)
    return engine, async_sessionmaker(engine, expire_on_commit=False)()


def _source() -> Source:
    return Source(
        slug="test",
        name="Test",
        kind="retailer",
        base_url="https://example.com",
        config={},
    )


@pytest.mark.parametrize(
    "scores, expected_id", [([0.93, 0.98], 2), ([0.98, 0.93], 1), ([0.98, 0.98], 1)]
)
async def test_match_selects_highest_score_and_preserves_first_tie(
    monkeypatch, scores, expected_id
):
    products = [
        Product(id=i, title=f"candidate {i}", normalized_title=f"candidate {i}") for i in (1, 2)
    ]
    monkeypatch.setattr(matching, "_candidate_products", AsyncMock(return_value=products))
    monkeypatch.setattr(matching, "lexical_score", lambda a, b: scores[int(b[-1]) - 1])
    monkeypatch.setattr(matching, "model_code_overlap", lambda a, b: 0.0)
    offer = Offer(title="subject", normalized_title="subject", embedding=b"already embedded")

    result = await matching.match_offer(AsyncMock(), offer, use_llm=False)

    assert result.product_id == offer.product_id == expected_id
    assert result.score == max(scores)
    assert result.created is False


async def test_grey_zone_merges_when_llm_judges_same(tmp_path, monkeypatch) -> None:
    engine, session = await _database(tmp_path / "grey_same.db")
    try:
        source = _source()
        existing = Product(
            title="Alpha Phone 128GB",
            normalized_title="alpha phone 128gb",
            attrs={"price_hint_eur": 520.0},
        )
        session.add_all([source, existing])
        await session.flush()

        offer = Offer(
            source_id=source.id,
            external_id="o1",
            url="https://example.com/o1",
            title="Alpha Phone 128GB Black",
            normalized_title="alpha phone 128gb black",
            current_price_eur=500.0,
            embedding=b"emb",
            raw={},
        )
        session.add(offer)
        await session.flush()

        with monkeypatch.context() as ctx:
            ctx.setattr(matching, "lexical_score", lambda a, b: 0.72)
            ctx.setattr(matching, "model_code_overlap", lambda a, b: 0.0)
            judge_mock = AsyncMock(return_value=(MatchVerdict.SAME, 0.85, "same model"))
            ctx.setattr(matching, "_llm_judge", judge_mock)

            result = await matching.match_offer(session, offer, use_llm=True)

            assert result.method == "llm"
            assert result.product_id == existing.id
            assert offer.product_id == existing.id
            assert result.created is False
            judge_mock.assert_awaited_once_with(offer.title, existing.title, 500.0, 520.0)
    finally:
        await session.close()
        await engine.dispose()

    # Verify _llm_judge formats EUR prices into the prompt when price_a / price_b are passed.
    captured: list[str] = []

    async def fake_generate_json(prompt, schema, system=None):
        captured.append(prompt)
        return {"verdict": "same", "confidence": 0.9, "reason": "match"}

    monkeypatch.setattr(matching.llm, "generate_json", fake_generate_json)
    verdict = await matching._llm_judge("Phone A", "Phone B", price_a=500.0, price_b=520.0)
    assert verdict == (MatchVerdict.SAME, 0.9, "match")
    assert "Product A: Phone A (500.00 EUR)" in captured[0]
    assert "Product B: Phone B (520.00 EUR)" in captured[0]


@pytest.mark.parametrize(
    "judge_return",
    [(MatchVerdict.VARIANT, 0.9, "different storage"), None],
)
async def test_grey_zone_creates_standalone_product_on_variant_or_offline_llm(
    tmp_path, monkeypatch, judge_return
) -> None:
    engine, session = await _database(tmp_path / "grey_new.db")
    try:
        source = _source()
        existing = Product(
            title="Alpha Phone 128GB",
            normalized_title="alpha phone 128gb",
            attrs={"price_hint_eur": 500.0},
        )
        session.add_all([source, existing])
        await session.flush()

        offer = Offer(
            source_id=source.id,
            external_id="o2",
            url="https://example.com/o2",
            title="Alpha Phone 256GB",
            normalized_title="alpha phone 256gb",
            current_price_eur=600.0,
            embedding=b"emb",
            raw={},
        )
        session.add(offer)
        await session.flush()

        monkeypatch.setattr(matching, "lexical_score", lambda a, b: 0.72)
        monkeypatch.setattr(matching, "model_code_overlap", lambda a, b: 0.0)
        monkeypatch.setattr(matching, "_llm_judge", AsyncMock(return_value=judge_return))

        result = await matching.match_offer(session, offer, use_llm=True)

        assert result.method == "new"
        assert result.created is True
        assert offer.product_id is not None
        assert offer.product_id != existing.id
        assert result.product_id == offer.product_id
    finally:
        await session.close()
        await engine.dispose()


def test_migration_0008_drops_and_restores_match_candidates(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "mig.db"
    monkeypatch.setattr(settings, "database_url", f"sqlite+aiosqlite:///{db_path}")

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))

    engine = sa.create_engine(f"sqlite:///{db_path}")
    try:
        command.upgrade(cfg, "head")
        assert "match_candidates" not in sa.inspect(engine).get_table_names()

        command.downgrade(cfg, "0007_source_packs")
        assert "match_candidates" in sa.inspect(engine).get_table_names()

        command.upgrade(cfg, "head")
        assert "match_candidates" not in sa.inspect(engine).get_table_names()
    finally:
        engine.dispose()
