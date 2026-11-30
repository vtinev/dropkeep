from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pricewatch.core.models import Base, Source, Watch
from pricewatch.promos import service
from pricewatch.promos.schemas import PromoItem
from pricewatch.promos.watch import (
    PromoCriteria,
    default_name,
    format_promotions,
    match,
    triggers,
)

SOFIA = ZoneInfo("Europe/Sofia")


def test_criteria_validation() -> None:
    with pytest.raises(ValidationError):
        PromoCriteria()  # nothing to match on
    with pytest.raises(ValidationError):
        PromoCriteria(keywords=["кафе"], schedule={"mode": "daily", "times": ["25:00"]})
    with pytest.raises(ValidationError):
        PromoCriteria(
            keywords=["кафе"], schedule={"mode": "weekly", "times": ["08:00"], "days": []}
        )
    c = PromoCriteria(
        keywords=[" кафе ", "Кафе", "parkside"],
        chains=["lidl", "nope"],
        categories=["diy", "bogus"],
        schedule={"mode": "daily", "times": ["18:00", "08:00", "08:00"]},
    )
    assert c.keywords == ["кафе", "parkside"]
    assert c.chains == ["lidl"] and c.categories == ["diy"]
    assert c.schedule.times == ["08:00", "18:00"]
    assert default_name(c) == "кафе, parkside"


def test_triggers_fire_at_chosen_sofia_times() -> None:
    watch = Watch(
        type="promotion",
        name="w",
        check_interval_minutes=60,
        criteria={
            "keywords": ["кафе"],
            "schedule": {"mode": "weekly", "times": ["08:30"], "days": [0, 3]},
        },
    )
    (trigger,) = triggers(watch)
    # From a Tuesday, the next run is Thursday 08:30 Sofia time.
    nxt = trigger.get_next_fire_time(None, datetime(2026, 10, 20, 12, 0, tzinfo=SOFIA))
    assert (nxt.weekday(), nxt.hour, nxt.minute) == (3, 8, 30)

    watch.criteria = {"keywords": ["x"], "schedule": {"mode": "daily", "times": ["07:00", "19:00"]}}
    assert len(triggers(watch)) == 2


async def test_match_any_keyword_and_filters(tmp_path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'w.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session = async_sessionmaker(engine, expire_on_commit=False)()
    try:
        source = Source(
            slug="promo_test", name="t", kind="chain", base_url="https://e.com", config={}
        )
        session.add(source)
        await session.flush()
        await service.ingest_promotions(
            session,
            source,
            [
                PromoItem(
                    chain="lidl",
                    external_id="1",
                    title="Кафе на зърна Lavazza",
                    price=9,
                    old_price=15,
                ),
                PromoItem(
                    chain="lidl",
                    external_id="2",
                    title="Винтоверт Parkside",
                    price=30,
                    old_price=35,
                ),
                PromoItem(
                    chain="kaufland",
                    external_id="3",
                    title="Кафе мляно",
                    price=4,
                    loyalty="Kaufland Card",
                ),
                PromoItem(chain="kaufland", external_id="4", title="Ябълки", price=1),
            ],
            complete=True,
        )
        await session.commit()

        total, rows = await match(session, PromoCriteria(keywords=["кафе", "parkside"]))
        assert total == 3
        assert rows[0].title == "Кафе на зърна Lavazza"  # biggest discount first

        total, _ = await match(session, PromoCriteria(keywords=["кафе"], hide_card_only=True))
        assert total == 1
        total, _ = await match(session, PromoCriteria(keywords=["кафе"], chains=["kaufland"]))
        assert total == 1
        total, _ = await match(session, PromoCriteria(categories=["diy"], min_discount=10))
        assert total == 1
        total, _ = await match(session, PromoCriteria(keywords=["кафе lavazza"], max_price_eur=5))
        assert total == 0  # every word of a keyword must match, then price filters
    finally:
        await session.close()
        await engine.dispose()


def test_message_format_stays_within_telegram_limit() -> None:
    items = [
        {
            "title": f"Продукт <{i}> " + "x" * 150,
            "chain": "Lidl",
            "url": f"https://e.com/{i}",
            "price_eur": 1.5,
            "old_price_eur": 2.0,
            "discount_pct": 25,
            "valid_to": "2026-10-26",
        }
        for i in range(20)
    ]
    text = format_promotions(
        {"watch_name": "Кафе", "shown": 30, "total": 30, "only_new": True, "items": items}
    )
    assert len(text) <= 4096
    assert text.startswith("🏷 <b>Кафе</b>  ·  30 new offers")
    assert "\n<b>Lidl</b>\n" in text  # offers are grouped under a store heading
    assert "&lt;0&gt;" in text  # titles are escaped
    assert "more on the Promotions page" in text
    assert "until 26.10" in text
