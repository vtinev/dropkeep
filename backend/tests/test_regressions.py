import asyncio

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pricewatch.api.routers.catalog import decide_match, merge_products
from pricewatch.core.models import Base, MatchCandidate, Offer, Product, Source, Watch
from pricewatch.core.schemas import RawItem
from pricewatch.scraping.pipeline import ingest_offer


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


async def test_product_merge_preserves_watches(tmp_path) -> None:
    engine, session = await _database(tmp_path / "merge.db")
    try:
        target = Product(title="Target", normalized_title="target", attrs={})
        other = Product(title="Other", normalized_title="other", attrs={})
        source = _source()
        session.add_all([target, other, source])
        await session.flush()
        offer = Offer(
            source_id=source.id,
            product_id=other.id,
            external_id="1",
            url="https://example.com/1",
            title="Other",
            raw={},
        )
        watch = Watch(type="product", name="Keep me", product_id=other.id, criteria={})
        session.add_all([offer, watch])
        await session.commit()

        result = await merge_products(session, target.id, other.id)

        assert result == {"merged": True, "offers_moved": 1, "watches_moved": 1}
        assert (await session.get(Offer, offer.id)).product_id == target.id
        assert (await session.get(Watch, watch.id)).product_id == target.id
        assert await session.get(Product, other.id) is None
    finally:
        await session.close()
        await engine.dispose()


async def test_rejected_match_gets_a_standalone_product(tmp_path) -> None:
    engine, session = await _database(tmp_path / "reject.db")
    try:
        source = _source()
        candidate_product = Product(title="Candidate", normalized_title="candidate", attrs={})
        session.add_all([source, candidate_product])
        await session.flush()
        offer = Offer(
            source_id=source.id,
            external_id="2",
            url="https://example.com/2",
            title="Different item",
            current_price_eur=49,
            raw={},
        )
        session.add(offer)
        await session.flush()
        candidate = MatchCandidate(
            offer_id=offer.id,
            product_id=candidate_product.id,
            similarity=0.7,
        )
        session.add(candidate)
        await session.commit()

        assert await decide_match(session, candidate.id, "reject") == {"status": "rejected"}
        await session.refresh(offer)
        standalone = await session.get(Product, offer.product_id)
        assert standalone is not None
        assert standalone.title == "Different item"
        assert standalone.id != candidate_product.id
    finally:
        await session.close()
        await engine.dispose()


async def test_ingest_emits_landed_price_changes_and_records_shipping(tmp_path) -> None:
    engine, session = await _database(tmp_path / "shipping.db")
    try:
        source = _source()
        session.add(source)
        await session.flush()
        first = RawItem(
            external_id="3",
            url="https://example.com/3",
            title="Shipped item",
            price=100,
            shipping=5,
        )
        await ingest_offer(session, source, first)
        await session.commit()

        second = first.model_copy(update={"shipping": 10})
        stats = await ingest_offer(session, source, second)
        await session.commit()

        event = next(event for event in stats.events if event.kind == "price_change")
        assert event.old_price_eur == 105
        assert event.new_price_eur == 110
        points = list((await session.execute(sa.select(Base.metadata.tables["price_points"]))).all())
        assert len(points) == 2
    finally:
        await session.close()
        await engine.dispose()
