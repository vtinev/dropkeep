import asyncio

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pricewatch.core.models import Base, Source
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
        points = list(
            (await session.execute(sa.select(Base.metadata.tables["price_points"]))).all()
        )
        assert len(points) == 2
    finally:
        await session.close()
        await engine.dispose()
