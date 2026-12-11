"""Floor, year, freshness, price-cut and multi-source filters on property listings."""

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from dropkeep.api.routers.listings import _LISTING_ORDER, ListingFilters
from dropkeep.core.models import Base, Listing, PricePoint, Source

NOW = datetime.now(UTC)


@pytest.fixture
async def session(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'filters.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        yield s
    await engine.dispose()


@pytest.fixture
async def listings(session):
    sources = [
        Source(slug=slug, name=slug, kind="real_estate", base_url=f"https://{slug}.bg", config={})
        for slug in ("imot", "homes")
    ]
    session.add_all(sources)
    await session.flush()
    rows = {
        # title: (source, floor, total_floors, year, posted days ago, first seen days ago)
        "ground": (0, 1, 6, 1975, 1, 1),
        "middle": (0, 3, 6, 2008, 20, 20),
        "top": (1, 6, 6, 2021, None, 2),
        "unknown": (1, None, None, None, None, 90),
    }
    made = {}
    for title, (src, floor, total, year, posted, seen) in rows.items():
        listing = Listing(
            source_id=sources[src].id,
            external_id=title,
            url=f"https://example.com/{title}",
            title=title,
            kind="real_estate",
            price_eur=100_000,
            floor=floor,
            total_floors=total,
            year_built=year,
            posted_at=NOW - timedelta(days=posted) if posted is not None else None,
            first_seen_at=NOW - timedelta(days=seen),
        )
        session.add(listing)
        made[title] = listing
    await session.flush()
    # "middle" dropped from 120k to 100k three days ago; "top" went up.
    made["middle"].last_price_change_at = NOW - timedelta(days=3)
    made["top"].last_price_change_at = NOW - timedelta(days=3)
    session.add_all(
        [
            PricePoint(
                listing_id=made["middle"].id, price_eur=120_000, observed_at=NOW - timedelta(days=5)
            ),
            PricePoint(
                listing_id=made["top"].id, price_eur=90_000, observed_at=NOW - timedelta(days=5)
            ),
        ]
    )
    await session.commit()
    return sources


async def titles(session, **kwargs) -> set[str]:
    stmt = ListingFilters(**kwargs).apply(sa.select(Listing.title))
    return set((await session.execute(stmt)).scalars())


async def test_floor_filters(session, listings):
    assert await titles(session, not_ground_floor=True) == {"middle", "top"}
    assert await titles(session, not_top_floor=True) == {"ground", "middle"}
    assert await titles(session, min_floor=2, max_floor=4) == {"middle"}


async def test_year_built(session, listings):
    assert await titles(session, min_year=2000) == {"middle", "top"}
    assert await titles(session, max_year=1990) == {"ground"}


async def test_published_within_falls_back_to_first_seen(session, listings):
    assert await titles(session, posted_within_days=7) == {"ground", "top"}


async def test_reduced_within_only_counts_cuts(session, listings):
    assert await titles(session, reduced_within_days=7) == {"middle"}
    assert await titles(session, reduced_within_days=1) == set()


async def test_several_sources(session, listings):
    ids = f"{listings[1].id}"
    assert await titles(session, source_ids=ids) == {"top", "unknown"}
    both = f"{listings[0].id},{listings[1].id}"
    assert len(await titles(session, source_ids=both)) == 4


async def test_sort_by_published(session, listings):
    stmt = sa.select(Listing.title).order_by(_LISTING_ORDER["posted"])
    assert list((await session.execute(stmt)).scalars()) == ["ground", "top", "middle", "unknown"]
