"""Property map placement by advertised area, and multi-type property filters."""

import json

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from dropkeep.adapters._bg_realestate import within_filters
from dropkeep.adapters.base import RawItem
from dropkeep.api.routers import listings
from dropkeep.core import places
from dropkeep.core.models import Base, Listing, Source
from dropkeep.core.schemas import Filters
from dropkeep.tasks import runner
from dropkeep.watches.engine import listing_matches_criteria

PLACES = {
    "Варна": {
        "center": [43.2141, 27.9147],
        "places": [
            {"name": "кв. Виница", "lat": 43.235, "lon": 28.0, "type": "suburb"},
            {"name": "Боровец - Юг", "lat": 43.15, "lon": 27.93, "type": "locality"},
            {"name": "кв. Владиславово", "lat": 43.25, "lon": 27.86, "type": "suburb"},
            {"name": "ж.к. Възраждане 1", "lat": 43.24, "lon": 27.87, "type": "suburb"},
            {"name": "Гръцката махала", "lat": 43.2, "lon": 27.92, "type": "quarter"},
            {"name": "Стана", "lat": 43.3, "lon": 27.7, "type": "locality"},
        ],
    }
}


@pytest.fixture(autouse=True)
def gazetteer(tmp_path, monkeypatch):
    path = tmp_path / "bg_places.json"
    path.write_text(json.dumps(PLACES, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(places, "_DATA", path)
    places._cities.cache_clear()
    places.match_area.cache_clear()
    places.locate_listing.cache_clear()
    yield
    places._cities.cache_clear()
    places.match_area.cache_clear()
    places.locate_listing.cache_clear()


@pytest.fixture
async def session(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'map.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        yield s
    await engine.dispose()


def test_area_names_normalise_across_spellings():
    assert places.area_key("кв. Виница") == places.area_key("ВИНИЦА") == "виница"
    assert places.area_key("м-т Боровец - юг") == "боровец юг"
    assert places.area_key("жк. Възраждане 1") == "възраждане 1"
    assert places.area_key("Банкя (гр.)") == "банкя"
    assert places.area_key("с.Звездица") == "звездица"
    assert places.area_key("Сотира") == "сотира"  # "со" is only a prefix before a dot or space


@pytest.mark.parametrize(
    ("district", "area"),
    [
        ("Виница", "кв. Виница"),
        ("кв. Виница", "кв. Виница"),
        ("м-т Боровец - юг", "Боровец - Юг"),
        ("Възраждане 1", "ж.к. Възраждане 1"),
        ("Гръцка махала", "Гръцката махала"),  # close spelling
        ("Владиславово 3", "кв. Владиславово"),  # trailing number dropped
    ],
)
def test_district_text_finds_its_area(district, area):
    spot = places.locate_listing("Варна", district)
    assert spot is not None and spot.area == area


def test_title_is_used_when_the_district_is_missing_or_just_the_city():
    spot = places.locate_listing("Варна", None, "Варна", "Тристаен апартамент във Владиславово")
    assert spot.area == "кв. Владиславово"
    # Field names like "Стана" are ordinary words, so free text never matches them.
    assert places.locate_listing("Варна", "Варна", None, "Тристаен в Стана").area is None
    fallback = places.locate_listing("Варна", None, None, "Двустаен")
    assert fallback.area is None and (fallback.lat, fallback.lon) == (43.2141, 27.9147)
    assert places.locate_listing("San Francisco", None) is None


async def _listings(session):
    source = Source(
        slug="imot", name="imot.bg", kind="real_estate", base_url="https://imot.bg", config={}
    )
    session.add(source)
    await session.flush()
    rows = [
        ("Двустаен", "кв. Виница", "apartment", 90_000),
        ("Тристаен", "Виница", "apartment", 150_000),
        ("Къща", "м-т Боровец - юг", "house", 200_000),
        ("Парцел", None, "plot", 30_000),
    ]
    for i, (title, district, ptype, price) in enumerate(rows):
        session.add(
            Listing(
                source_id=source.id,
                external_id=str(i),
                url=f"https://imot.bg/{i}",
                title=title,
                kind="real_estate",
                city="Варна",
                district=district,
                property_type=ptype,
                price_eur=price,
            )
        )
    session.add(
        Listing(
            source_id=source.id,
            external_id="us",
            url="https://fb/us",
            title="Washer",
            kind="real_estate",
            city="San Francisco",
            price_eur=50,
        )
    )
    await session.flush()


async def test_map_groups_every_match_by_area(session):
    await _listings(session)
    result = await listings.listing_map(session, listings.ListingFilters(kind="real_estate"))
    assert result["total"] == 5 and result["placed"] == 4
    groups = {g["area"]: g for g in result["groups"]}
    vinitsa = groups["кв. Виница"]
    assert vinitsa["count"] == 2 and vinitsa["precision"] == "area"
    assert (vinitsa["min_price"], vinitsa["max_price"]) == (90_000, 150_000)
    assert sorted(vinitsa["districts"]) == ["Виница", "кв. Виница"]
    assert groups[None]["precision"] == "city" and groups[None]["count"] == 1


async def test_an_area_of_unpriced_listings_still_maps(session):
    await _listings(session)
    source_id = (await session.execute(sa.select(Source.id))).scalar_one()
    for i in range(2):  # "price on request" adverts
        session.add(
            Listing(
                source_id=source_id,
                external_id=f"np{i}",
                url=f"https://imot.bg/np{i}",
                title="Ателие",
                kind="real_estate",
                city="Варна",
                district="Стана",
                property_type="studio",
                price_eur=None,
            )
        )
    await session.flush()
    groups = {
        g["area"]: g
        for g in (await listings.listing_map(session, listings.ListingFilters(kind="real_estate")))[
            "groups"
        ]
    }
    assert groups["Стана"]["count"] == 2 and groups["Стана"]["min_price"] is None


async def test_listings_accept_several_property_types(session):
    await _listings(session)
    filters = listings.ListingFilters(kind="real_estate", property_types="house,plot")
    rows = list((await session.execute(filters.apply(sa.select(Listing)))).scalars())
    assert sorted(r.property_type for r in rows) == ["house", "plot"]
    legacy = listings.ListingFilters(kind="real_estate", property_type="house")
    assert len(list((await session.execute(legacy.apply(sa.select(Listing)))).scalars())) == 1
    mapped = await listings.listing_map(
        session, listings.ListingFilters(kind="real_estate", property_types="apartment")
    )
    assert [g["count"] for g in mapped["groups"]] == [2]


def test_watch_criteria_match_any_of_several_types():
    listing = Listing(
        title="Къща", kind="real_estate", city="Варна", property_type="house", price_eur=1
    )
    assert listing_matches_criteria(listing, {"property_types": ["apartment", "house"]})
    assert not listing_matches_criteria(listing, {"property_types": ["apartment", "plot"]})
    assert listing_matches_criteria(listing, {"property_type": "house"})  # older watches


def test_filters_split_into_one_search_per_type():
    assert Filters().per_property_type() == [Filters()]
    legacy = Filters(property_type="house")
    assert legacy.per_property_type() == [legacy]
    parts = Filters(property_types=["apartment", "house"], city="Варна").per_property_type()
    assert [(p.property_type, p.property_types, p.city) for p in parts] == [
        ("apartment", [], "Варна"),
        ("house", [], "Варна"),
    ]


async def test_collection_runs_each_type_and_drops_repeats():
    calls: list[str | None] = []

    class FakeAdapter:
        slug = "fake"

        def missing_settings(self):
            return []

        async def crawl(self, query, filters):
            calls.append(filters.property_type)
            for i in range(3):
                yield RawItem(
                    external_id=f"{filters.property_type}{i}",
                    title=f"{filters.property_type} {i}",
                    url=f"https://x/{filters.property_type}/{i}",
                    price=1,
                )
            yield RawItem(external_id="shared", title="shared", url="https://x/shared", price=1)

    items, error = await runner._collect(
        FakeAdapter(), None, Filters(property_types=["apartment", "house"]), False
    )
    assert error is None and calls == ["apartment", "house"]
    assert len(items) == 7  # 4 + 4, minus the advert both searches returned


def test_a_watch_can_name_hundreds_of_neighbourhoods():
    from pydantic import ValidationError

    many = [f"Квартал {i}" for i in range(300)]
    assert len(Filters(districts=many).districts) == 300
    with pytest.raises(ValidationError):
        Filters(districts=[f"Квартал {i}" for i in range(501)])


def test_every_property_adapter_filters_cards_the_same_way():
    def card(**kw):
        return RawItem(external_id="1", url="https://x/1", title="Апартамент", **kw)

    budget = Filters(max_price_eur=100_000, min_area_m2=50, min_rooms=2, districts=["Виница"])
    good = card(price=150_000, currency="BGN", area_m2=60, rooms=2, district="Виница")
    assert within_filters(good, budget)  # 150 000 лв is about 76 700 €
    assert not within_filters(good.model_copy(update={"price": 250_000}), budget)
    # A missing value fails a minimum but passes a maximum.
    assert not within_filters(good.model_copy(update={"area_m2": None}), budget)
    assert within_filters(good.model_copy(update={"price": None}), budget)
    # The neighbourhood may be named in the location line only.
    assert within_filters(
        good.model_copy(update={"district": None, "location": "Варна, кв. Виница"}), budget
    )
    assert not within_filters(good.model_copy(update={"district": "Галата"}), budget)


async def test_portal_labels_are_stored_as_canonical_types(tmp_path):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from dropkeep.core.enums import ListingKind
    from dropkeep.scraping.pipeline import ingest_listing

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'ingest.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        source = Source(
            slug="imot", name="imot.bg", kind="real_estate", base_url="https://imot.bg", config={}
        )
        session.add(source)
        await session.flush()
        item = RawItem(
            external_id="1",
            url="https://imot.bg/1",
            title="Продава 2-СТАЕН, Варна",
            price=90000,
            property_type="2-СТАЕН",
            city="Варна",
        )
        await ingest_listing(session, source, item, ListingKind.REAL_ESTATE)
        listing = (await session.execute(sa.select(Listing))).scalar_one()
        assert (listing.property_type, listing.rooms) == ("apartment", 2)
        assert listing.attrs["property_type_source"] == "2-СТАЕН"
    await engine.dispose()
