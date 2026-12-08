"""Migrations at startup, word matching, price history, store health, pruning."""

from datetime import date, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from dropkeep.core.db import _migrate
from dropkeep.core.models import (
    Base,
    Notification,
    PromoPriceHistory,
    Promotion,
    PromotionAlert,
    ScrapeRun,
    Source,
    Watch,
    utcnow,
)
from dropkeep.promos import history, service
from dropkeep.promos.query import text_conditions
from dropkeep.promos.schemas import PromoItem
from dropkeep.promos.watch import PromoCriteria, format_promotions, match
from dropkeep.tasks.health import check_source_health


@pytest.fixture
async def session(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 't.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    s = async_sessionmaker(engine, expire_on_commit=False)()
    try:
        yield s
    finally:
        await s.close()
        await engine.dispose()


async def _source(session, slug="promo_test", kind="chain") -> Source:
    source = Source(slug=slug, name="Test store", kind=kind, base_url="https://e.com", config={})
    session.add(source)
    await session.flush()
    return source


# ------------------------------------------------------------- migrations
def test_fresh_database_is_created_and_stamped(tmp_path) -> None:
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    with engine.begin() as conn:
        _migrate(conn)
    with engine.connect() as conn:
        tables = set(sa.inspect(conn).get_table_names())
        version = conn.execute(sa.text("select version_num from alembic_version")).scalar_one()
    assert {"sources", "promotions", "promo_price_history"} <= tables
    assert version == "0008_drop_match_candidates"


def test_unversioned_database_is_upgraded_and_history_seeded(tmp_path) -> None:
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    old_tables = [t for t in Base.metadata.sorted_tables if t.name != "promo_price_history"]
    with engine.begin() as conn:
        Base.metadata.create_all(conn, tables=old_tables)
        conn.execute(
            sa.text(
                "insert into sources (slug, name, kind, base_url, country, enabled, default_tier,"
                " rate_limit_rps, cache_ttl_seconds, schedule_minutes, config, consecutive_blocks,"
                " needs_attention, created_at, updated_at) values ('s','S','chain','https://e',"
                " 'BG', 1, 'http', 1, 1, 60, '{}', 0, 0, '2026-10-01', '2026-10-01')"
            )
        )
        conn.execute(
            sa.text(
                "insert into promotions (source_id, chain, external_id, title, normalized_title,"
                " currency, price_eur, old_price_eur, category, is_active, first_seen_at,"
                " last_seen_at, raw) values (1, 'lidl', 'lidl:1', 'Кафе', 'kafe', 'EUR', 4.99,"
                " 6.99, 'groceries', 1, '2026-10-10 08:00:00', '2026-10-12 08:00:00', '{}')"
            )
        )
    with engine.begin() as conn:
        _migrate(conn)
    with engine.connect() as conn:
        version = conn.execute(sa.text("select version_num from alembic_version")).scalar_one()
        seeded = conn.execute(
            sa.text(
                "select chain, product_key, price_eur, first_seen, last_seen from promo_price_history"
            )
        ).all()
    assert version == "0008_drop_match_candidates"
    assert seeded == [("lidl", "kafe", 4.99, "2026-10-10", "2026-10-12")]
    # Running again is a no-op.
    with engine.begin() as conn:
        _migrate(conn)


# --------------------------------------------------------------- matching
async def _titles(session, q: str) -> list[str]:
    rows = (
        await session.execute(
            sa.select(Promotion.title).where(*text_conditions(q)).order_by(Promotion.id)
        )
    ).scalars()
    return list(rows)


async def test_word_start_exclude_and_exact(session) -> None:
    source = await _source(session)
    await service.ingest_promotions(
        session,
        source,
        [
            PromoItem(chain="lidl", external_id="1", title="Кафе мляно Lavazza", price=5),
            PromoItem(chain="lidl", external_id="2", title="Кафеварка Silvercrest", price=40),
            PromoItem(chain="lidl", external_id="3", title="Маса за кафе", price=60),
            PromoItem(chain="lidl", external_id="4", title="Чай без кофеин декафе", price=2),
        ],
        complete=True,
    )
    await session.flush()
    assert await _titles(session, "кафе") == [
        "Кафе мляно Lavazza",
        "Кафеварка Silvercrest",
        "Маса за кафе",
    ]  # "декафе" does not start with "кафе"
    assert await _titles(session, "кафе -кафеварка -маса") == ["Кафе мляно Lavazza"]
    assert await _titles(session, '"кафе"') == ["Кафе мляно Lavazza", "Маса за кафе"]

    criteria = PromoCriteria(keywords=["кафе", "-кафеварка"], exclude=["маса"])
    assert criteria.keywords == ["кафе"] and criteria.exclude == ["маса", "кафеварка"]
    total, rows = await match(session, criteria)
    assert total == 1 and rows[0].title == "Кафе мляно Lavazza"


# ---------------------------------------------------------- price history
def _spell(price, old, start, end) -> PromoPriceHistory:
    return PromoPriceHistory(
        chain="lidl",
        product_key="k",
        price_eur=price,
        old_price_eur=old,
        first_seen=start,
        last_seen=end,
    )


def test_judge_verdicts() -> None:
    today = date(2026, 10, 19)
    week = timedelta(days=7)
    past = [_spell(4.99, 6.99, today - 8 * week, today - 7 * week)]
    started = today - timedelta(days=1)
    assert history.judge(4.49, 6.99, started, today, past)["kind"] == "best"
    assert history.judge(4.49, 6.99, started, today, past)["label"] == "Lowest price in 8 weeks"
    worse = history.judge(5.49, 6.99, started, today, past)
    assert worse["kind"] == "worse" and worse["label"].startswith("Was 4.99\u00a0€")
    assert history.judge(4.99, 6.99, started, today, past)["kind"] == "same"
    inflated = history.judge(4.99, 9.99, started, today, past)
    assert inflated["kind"] == "inflated" and "6.99" in inflated["label"]
    # No earlier spell, or the offer simply carried on from last week: nothing to say.
    assert history.judge(4.99, 6.99, started, today, []) is None
    recent = [_spell(4.99, 6.99, today - 9 * timedelta(days=1), today - timedelta(days=2))]
    assert history.judge(4.99, 6.99, started, today, recent) is None


async def test_record_extends_or_starts_spells(session) -> None:
    day = date(2026, 10, 1)
    seen = [history.Seen("lidl", "kafe", 4.99, 6.99)]
    assert await history.record(session, seen, day) == 1
    await session.flush()
    assert await history.record(session, seen, day + timedelta(days=3)) == 0  # same price: extended
    await session.flush()
    assert (
        await history.record(
            session, [history.Seen("lidl", "kafe", 3.99, 6.99)], day + timedelta(days=9)
        )
        == 1
    )
    await session.flush()
    rows = (
        (await session.execute(sa.select(PromoPriceHistory).order_by(PromoPriceHistory.id)))
        .scalars()
        .all()
    )
    assert [(r.price_eur, r.first_seen, r.last_seen) for r in rows] == [
        (4.99, day, day + timedelta(days=3)),
        (3.99, day + timedelta(days=9), day + timedelta(days=9)),
    ]


def test_message_shows_insight() -> None:
    text = format_promotions(
        {
            "watch_name": "Кафе",
            "shown": 1,
            "only_new": True,
            "items": [
                {
                    "title": "Кафе",
                    "chain": "Lidl",
                    "price_eur": 4.99,
                    "insight": {"kind": "inflated", "label": "“Was” price raised from 6.99 €"},
                }
            ],
        }
    )
    assert "⚠️ “Was” price raised from 6.99 €" in text


# ------------------------------------------------------------ store health
async def _run(session, source, status="ok", found=500) -> None:
    session.add(
        ScrapeRun(
            source_id=source.id, status=status, items_found=found, started_at=utcnow(), errors=[]
        )
    )
    await session.flush()


async def _health_messages(session) -> list[str]:
    rows = (
        await session.execute(
            sa.select(Notification)
            .where(Notification.event == "source_health")
            .order_by(Notification.id)
        )
    ).scalars()
    return [n.payload["state"] for n in rows]


async def test_broken_store_alerts_once_then_recovers(session) -> None:
    source = await _source(session)
    for _ in range(3):
        await _run(session, source)
        assert await check_source_health(session, source) is None

    await _run(session, source, found=0)
    assert await check_source_health(session, source) is None  # one bad run is a hiccup
    await _run(session, source, found=12)  # collapse: 12 vs usual 500
    assert await check_source_health(session, source) == "broken"
    await _run(session, source, status="error")
    assert await check_source_health(session, source) is None  # already told
    await _run(session, source)
    assert await check_source_health(session, source) == "recovered"
    assert await _health_messages(session) == ["broken", "recovered"]
    assert "health_alert" not in source.config


async def test_empty_search_is_fine_for_non_chain_sources(session) -> None:
    source = await _source(session, slug="shop", kind="retailer")
    for _ in range(3):
        await _run(session, source, found=0)
    assert await check_source_health(session, source) is None
    await _run(session, source, status="blocked")
    await _run(session, source, status="error")
    assert await check_source_health(session, source) == "broken"


# ---------------------------------------------------------------- pruning
async def test_prune_drops_only_long_finished_rows(session) -> None:
    from dropkeep.tasks import runner

    source = await _source(session)
    watch = Watch(type="promotion", name="w", criteria={"keywords": ["x"]})
    session.add(watch)
    old = (utcnow() - timedelta(days=120)).replace(tzinfo=None)
    session.add_all(
        [
            Promotion(
                source_id=source.id,
                chain="lidl",
                external_id="lidl:old",
                title="Old",
                is_active=False,
                last_seen_at=old,
            ),
            Promotion(
                source_id=source.id,
                chain="lidl",
                external_id="lidl:recent",
                title="Recent",
                is_active=False,
            ),
            Promotion(
                source_id=source.id,
                chain="lidl",
                external_id="lidl:live",
                title="Live",
                is_active=True,
                last_seen_at=old,
            ),
        ]
    )
    await session.flush()
    session.add_all(
        [
            PromotionAlert(
                watch_id=watch.id,
                promotion_key="ended",
                valid_to=service.today() - timedelta(days=60),
            ),
            PromotionAlert(watch_id=watch.id, promotion_key="current", valid_to=service.today()),
            _spell(1.0, None, date(2024, 1, 1), date(2024, 1, 8)),
        ]
    )
    await session.flush()

    counts = await runner.prune_promotions(session)
    assert counts == {"promotions": 1, "brochures": 0, "promotion_alerts": 1, "price_history": 1}
    left = (
        (await session.execute(sa.select(Promotion.title).order_by(Promotion.id))).scalars().all()
    )
    assert left == ["Recent", "Live"]


async def test_title_at_several_prices_is_not_recorded(session) -> None:
    day = date(2026, 10, 1)
    seen = [
        history.Seen("lidl", "bluza", 9.99, None),
        history.Seen("lidl", "bluza", 14.99, None),  # another product, same title
        history.Seen("lidl", "kafe", 4.99, None),
        history.Seen("lidl", "kafe", 4.99, None),  # listed twice, same price: fine
    ]
    assert await history.record(session, seen, day) == 1
    await session.flush()
    keys = (await session.execute(sa.select(PromoPriceHistory.product_key))).scalars().all()
    assert keys == ["kafe"]


async def test_degraded_empty_run_does_not_count_as_recovery(session) -> None:
    # An anti-bot page served with HTTP 200 leaves a run "degraded" with nothing found.
    # That is the same failure as a 403, not a sign the source works again.
    source = await _source(session, slug="comparison", kind="aggregator")
    await _run(session, source, status="blocked", found=0)
    await _run(session, source, status="blocked", found=0)
    assert await check_source_health(session, source) == "broken"
    await _run(session, source, status="degraded", found=0)
    assert await check_source_health(session, source) is None
    await _run(session, source, status="degraded", found=7)  # partly parsed, but found items
    assert await check_source_health(session, source) == "recovered"
