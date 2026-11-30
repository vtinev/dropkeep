"""Writes must not hold SQLite's lock while waiting on the local model."""

from contextlib import asynccontextmanager

import pricewatch.llm.embeddings as embeddings
import pricewatch.tasks.runner as runner
from pricewatch.core.enums import ListingKind
from pricewatch.core.models import Listing, Source
from pricewatch.core.schemas import RawItem
from tests.test_regressions import _database


def _item(external_id: str) -> RawItem:
    return RawItem(
        external_id=external_id,
        url=f"https://example.com/{external_id}",
        title=f"Двустаен {external_id}",
        description="Светъл апартамент",
        price=100000,
        currency="EUR",
    )


async def test_prime_embeddings_batches_only_unseen_items(tmp_path, monkeypatch) -> None:
    engine, session = await _database(tmp_path / "prime.db")
    try:
        source = Source(
            slug="t", name="T", kind="real_estate", base_url="https://example.com", config={}
        )
        session.add(source)
        await session.flush()
        session.add(
            Listing(
                source_id=source.id, kind="real_estate", external_id="old", url="u", title="Old"
            )
        )
        await session.commit()

        @asynccontextmanager
        async def scope():
            yield session

        calls: list[list[str]] = []

        async def fake_embed(texts):
            calls.append(texts)
            return [t.encode() for t in texts], "fake"

        monkeypatch.setattr(runner, "session_scope", scope)
        monkeypatch.setattr(embeddings, "embed_texts", fake_embed)

        items = [_item("old"), _item("a"), _item("b")]
        primed = await runner._prime_embeddings(source.id, items, ListingKind.REAL_ESTATE)

        assert set(primed) == {"a", "b"}
        assert len(calls) == 1 and len(calls[0]) == 2  # one batched call, known row skipped
        assert calls[0][0] == "Двустаен a Светъл апартамент"  # same text detect_repost embeds

        listing = Listing(
            source_id=source.id, kind="real_estate", external_id="a", url="u", title="t"
        )
        runner._apply_embeddings([listing], primed)
        assert listing.embedding == primed["a"]
    finally:
        await session.close()
        await engine.dispose()


async def test_enrichment_budget_falls_back_to_rules(monkeypatch) -> None:
    import asyncio

    calls: list[bool] = []

    async def fake_enrich(item, *, use_llm=True):
        calls.append(use_llm)
        if use_llm:
            await asyncio.sleep(3600)  # a model server that never answers
        return item

    monkeypatch.setattr(runner, "enrich_listing_item", fake_enrich)
    monkeypatch.setattr(runner, "_ENRICH_BUDGET_SECONDS", 0.05)
    items = [_item(str(n)).model_copy(update={"description": "x" * 400}) for n in range(5)]

    await asyncio.wait_for(runner._enrich_listings(items), 2)

    # First item tried AI, timed out and fell back; the rest went straight to rules.
    assert calls == [True, False, False, False, False, False]
