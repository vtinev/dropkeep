from datetime import timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pricewatch.api.routers.promotions import list_brochures, list_promotions, promotion_facets
from pricewatch.core.enums import PromoCategory
from pricewatch.core.models import Base, Source
from pricewatch.promos import service
from pricewatch.promos.categorize import categorize
from pricewatch.promos.schemas import BrochureItem, PromoItem


@pytest.mark.parametrize(
    ("title", "raw", "chain", "expected"),
    [
        ("Кафемашина Philips EP2220", None, "lidl", PromoCategory.ELECTRONICS),
        ("Кафе Lavazza на зърна 1 кг", None, "lidl", PromoCategory.DRINKS),
        ("Акумулаторен винтоверт Parkside 20 V", None, "lidl", PromoCategory.DIY),
        ("Кучешка храна Pedigree 10 кг", None, "kaufland", PromoCategory.PETS),
        ("Мляко за тяло Nivea 400 мл", None, "billa", PromoCategory.HOUSEHOLD),
        ("Прясно мляко 3% 1 л", None, "billa", PromoCategory.GROCERIES),
        ("Пелени Pampers 4", None, "kaufland", PromoCategory.KIDS),
        ("Моторно масло 5W30", None, "praktiker", PromoCategory.AUTO),
        ("KALLAX стелаж", None, "ikea", PromoCategory.HOME),
        ("Something unknown", None, "praktiker", PromoCategory.DIY),
        ("Something unknown", "Градина", "praktiker", PromoCategory.GARDEN),
        ("Моторно масло SEVAN 5W40", "Инструменти и оборудване", "homemax", PromoCategory.AUTO),
    ],
)
def test_categorize(title, raw, chain, expected) -> None:
    assert categorize(chain, title, raw) is expected


def test_category_hint_wins_and_bad_hint_is_ignored() -> None:
    assert categorize("lidl", "Бира", hint="garden") is PromoCategory.GARDEN
    assert categorize("lidl", "Бира", hint="nonsense") is PromoCategory.DRINKS


def test_promotion_values_discount_and_noise() -> None:
    values = service.promotion_values(
        PromoItem(chain="lidl", external_id="1", title="Бира", price=1.0, old_price=1.6)
    )
    assert values["discount_pct"] == 37.5
    assert values["old_price_eur"] == 1.6
    # A "regular" price that is not higher is not a discount.
    noisy = service.promotion_values(
        PromoItem(chain="lidl", external_id="2", title="Бира", price=2.0, old_price=2.0)
    )
    assert noisy["old_price_eur"] is None and noisy["discount_pct"] is None
    # BGN is converted at the fixed rate.
    bgn = service.promotion_values(
        PromoItem(chain="lidl", external_id="3", title="Хляб", price=1.95583, currency="BGN")
    )
    assert bgn["price_eur"] == 1.0


async def _db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'promo.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)()


def _source(slug: str = "promo_test") -> Source:
    return Source(slug=slug, name=slug, kind="chain", base_url="https://example.com", config={})


async def test_ingest_retires_missing_and_expired_only_after_complete_run(tmp_path) -> None:
    engine, session = await _db(tmp_path)
    today = service.today()
    try:
        source = _source()
        session.add(source)
        await session.flush()
        first = [
            PromoItem(chain="lidl", external_id="a", title="Бира", price=1, old_price=2),
            PromoItem(chain="lidl", external_id="b", title="Хляб", price=1),
            PromoItem(
                chain="lidl",
                external_id="old",
                title="Сирене",
                price=5,
                valid_to=today - timedelta(days=1),
            ),
            PromoItem(chain="nochain", external_id="x", title="Unknown chain", price=1),
        ]
        stats = await service.ingest_promotions(session, source, first, complete=True)
        await session.commit()
        assert stats["new"] == 2  # unknown chain and already-expired offer skipped

        # An incomplete (failed) run must not retire "b".
        stats = await service.ingest_promotions(session, source, first[:1], complete=False)
        await session.commit()
        result = await list_promotions(
            session,
            when="all",
            limit=50,
            offset=0,
            sort="discount",
            q=None,
            category=None,
            chains=None,
            segment=None,
            min_discount=None,
            hide_card_only=False,
        )
        assert {item["title"] for item in result["items"]} == {"Бира", "Хляб"}

        stats = await service.ingest_promotions(session, source, first[:1], complete=True)
        await session.commit()
        assert stats["retired"] >= 1
        result = await list_promotions(
            session,
            when="all",
            limit=50,
            offset=0,
            sort="discount",
            q=None,
            category=None,
            chains=None,
            segment=None,
            min_discount=None,
            hide_card_only=False,
        )
        assert [item["title"] for item in result["items"]] == ["Бира"]
    finally:
        await session.close()
        await engine.dispose()


async def test_listing_filters_and_facets(tmp_path) -> None:
    engine, session = await _db(tmp_path)
    today = service.today()
    try:
        source = _source()
        session.add(source)
        await session.flush()
        items = [
            PromoItem(chain="lidl", external_id="1", title="Бира Загорка", price=1, old_price=2),
            PromoItem(
                chain="lidl",
                external_id="2",
                title="Винтоверт Parkside",
                price=30,
                old_price=40,
                loyalty="Lidl Plus",
            ),
            PromoItem(chain="kaufland", external_id="3", title="Ябълки", price=1.2),
            PromoItem(
                chain="kaufland",
                external_id="4",
                title="Сирене",
                price=6,
                valid_from=today + timedelta(days=2),
            ),
        ]
        await service.ingest_promotions(session, source, items, complete=True)
        await service.ingest_brochures(
            session,
            source,
            [
                BrochureItem(
                    chain="lidl",
                    external_id="w43",
                    title="Lidl 20-26.10",
                    url="https://example.com/b",
                    valid_from=today,
                    valid_to=today + timedelta(days=6),
                )
            ],
            complete=True,
        )
        await session.commit()

        common = dict(q=None, segment=None, min_discount=None, hide_card_only=False)
        now = await list_promotions(
            session,
            when="now",
            category=None,
            chains=None,
            sort="discount",
            limit=50,
            offset=0,
            **common,
        )
        assert now["total"] == 3  # upcoming cheese excluded
        assert now["items"][0]["title"] == "Бира Загорка"  # biggest discount first

        diy = await list_promotions(
            session,
            when="now",
            category="diy",
            chains=None,
            sort="price",
            limit=50,
            offset=0,
            **common,
        )
        assert [i["title"] for i in diy["items"]] == ["Винтоверт Parkside"]

        no_card = await list_promotions(
            session,
            when="now",
            category=None,
            chains="lidl",
            sort="price",
            limit=50,
            offset=0,
            q=None,
            segment=None,
            min_discount=None,
            hide_card_only=True,
        )
        assert [i["title"] for i in no_card["items"]] == ["Бира Загорка"]

        found = await list_promotions(
            session,
            when="now",
            category=None,
            chains=None,
            sort="price",
            limit=50,
            offset=0,
            q="загорка",
            segment=None,
            min_discount=None,
            hide_card_only=False,
        )
        assert found["total"] == 1

        upcoming = await list_promotions(
            session,
            when="upcoming",
            category=None,
            chains=None,
            sort="ending",
            limit=50,
            offset=0,
            **common,
        )
        assert [i["title"] for i in upcoming["items"]] == ["Сирене"]

        facets = await promotion_facets(
            session, when="now", category="drinks", chains=None, **common
        )
        counts = {c["key"]: c["count"] for c in facets["categories"]}
        # Category counts ignore the selected category; store counts respect it.
        assert counts["drinks"] == 1 and counts["diy"] == 1 and counts["groceries"] == 1
        stores = {s["slug"]: s for s in facets["stores"]}
        assert stores["lidl"]["count"] == 1 and stores["kaufland"]["count"] == 0
        assert stores["lidl"]["has_brochures"] is True

        brochures = await list_brochures(session, chains=None, segment=None, when="all")
        assert [b["chain_name"] for b in brochures] == ["Lidl"]
    finally:
        await session.close()
        await engine.dispose()


async def test_stale_undated_items_are_hidden(tmp_path) -> None:
    import sqlalchemy as sa

    from pricewatch.core.models import Brochure, Promotion, utcnow

    engine, session = await _db(tmp_path)
    today = service.today()
    try:
        source = _source()
        session.add(source)
        await session.flush()
        await service.ingest_promotions(
            session,
            source,
            [
                PromoItem(chain="lidl", external_id="fresh", title="Хляб", price=1),
                PromoItem(chain="lidl", external_id="abandoned", title="Сирене", price=5),
                PromoItem(
                    chain="lidl",
                    external_id="ancient",
                    title="Мляко",
                    price=1,
                    valid_from=today - timedelta(days=120),
                ),
            ],
            complete=False,
        )
        await service.ingest_brochures(
            session,
            source,
            [
                BrochureItem(
                    chain="metro",
                    external_id="wine",
                    title="Вино 2025",
                    url="https://e.com/w",
                    valid_from=today - timedelta(days=380),
                ),
                BrochureItem(
                    chain="metro", external_id="now", title="Седмична", url="https://e.com/n"
                ),
            ],
            complete=False,
        )
        await session.flush()
        # The store stopped listing this one five days ago.
        long_ago = (utcnow() - timedelta(days=5)).replace(tzinfo=None)
        await session.execute(
            sa.update(Promotion)
            .where(Promotion.external_id == "lidl:abandoned")
            .values(last_seen_at=long_ago)
        )
        await session.commit()

        result = await list_promotions(
            session,
            when="all",
            limit=50,
            offset=0,
            sort="price",
            q=None,
            category=None,
            chains=None,
            segment=None,
            min_discount=None,
            hide_card_only=False,
        )
        assert [i["title"] for i in result["items"]] == ["Хляб"]
        brochures = await list_brochures(session, chains=None, segment=None, when="all")
        assert [b["title"] for b in brochures] == ["Седмична"]
        assert (
            await session.execute(sa.select(sa.func.count()).select_from(Brochure))
        ).scalar_one() == 2
    finally:
        await session.close()
        await engine.dispose()
