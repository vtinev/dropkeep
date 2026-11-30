"""Region and settlement selection across saved data, watches and collectors."""

from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from pydantic import ValidationError

from pricewatch.adapters.alo import AloBgAdapter
from pricewatch.adapters.imot import ImotBgAdapter
from pricewatch.api.routers.catalog import ListingFilters, property_locations
from pricewatch.core.models import Listing
from pricewatch.core.property_locations import matches_location, parse_settlements
from pricewatch.core.schemas import Filters, RawItem
from pricewatch.watches.engine import listing_matches_criteria


def village(**changes):
    return RawItem(
        external_id="house",
        url="https://example.com/house",
        title="Къща",
        city="област Варна",
        district="с. Звездица",
        location="с. Звездица, област Варна",
        **changes,
    )


def test_directory_parsing_keeps_smaller_places_and_ignores_other_regions():
    html = """<a href="/?location_ids=591&amp;region_id=3">Звездица (14)</a>
    <a href="/?region_id=3&amp;location_ids=555">Аксаково (15)</a>
    <a href="/?region_id=2&amp;location_ids=591">Wrong region (4)</a>
    <a href="/?location_ids=591&amp;region_id=3"><span class="city-link__name">Звездица</span>
    <span class="city-link__type">село</span><span class="city-link__count">14</span></a>"""
    assert parse_settlements(html, 3) == [
        {"value": "Аксаково", "id": 555},
        {"value": "Звездица", "id": 591},
    ]


def test_region_and_settlement_matching_accepts_both_portal_address_orders():
    item = village()
    assert matches_location(item, "Варна", None)
    assert matches_location(item, "Варна", "Звездица")
    item.city, item.district = "Звездица", None
    assert matches_location(item, "Варна", "Звездица")
    assert not matches_location(item, "Бургас", "Звездица")
    assert not matches_location(item, "Варна", "Аксаково")
    item.attrs["region"] = "Бургас"
    assert not matches_location(item, "Варна", "Звездица")


def test_watches_preserve_region_and_reject_same_name_in_another_region():
    item = village()
    listing = Listing(
        title=item.title, city=item.city, district=item.district, location=item.location, attrs={}
    )
    criteria = Filters(region="Варна", city="Звездица").model_dump()
    assert listing_matches_criteria(listing, criteria)
    assert not listing_matches_criteria(listing, {**criteria, "region": "Бургас"})
    with pytest.raises(ValidationError, match="Unknown Bulgarian region"):
        Filters(region="not-a-region")


def test_sql_filters_include_old_regional_rows_and_new_region_metadata():
    engine = sa.create_engine("sqlite://")
    Listing.__table__.create(engine)
    rows = [
        dict(
            id=1,
            city="област Варна",
            district="с.Звездица",
            location="с.Звездица, област Варна",
            attrs={},
        ),
        dict(
            id=2,
            city="Звездица",
            district=None,
            location="Звездица, област Варна",
            attrs={"region": "Варна"},
        ),
        dict(
            id=3,
            city="Звездица",
            district=None,
            location="Звездица, област Бургас",
            attrs={"region": "Бургас"},
        ),
        dict(id=4, city="Варна", district="Виница", location="Варна", attrs={}),
    ]
    with engine.begin() as conn:
        for row in rows:
            conn.execute(
                sa.insert(Listing).values(
                    source_id=1,
                    external_id=str(row["id"]),
                    url=f"https://example.com/{row['id']}",
                    title="Къща",
                    kind="real_estate",
                    **row,
                )
            )
        assert conn.execute(
            ListingFilters(region="Варна").apply(sa.select(Listing.id))
        ).scalars().all() == [1, 2, 4]
        assert conn.execute(
            ListingFilters(region="Варна", city="Звездица").apply(sa.select(Listing.id))
        ).scalars().all() == [1, 2]
    engine.dispose()


async def test_location_endpoint_uses_directory(monkeypatch):
    from pricewatch.core import property_locations as locations

    async def choices(region):
        assert region == "Варна"
        return [{"value": "Звездица", "id": 591}]

    monkeypatch.setattr(locations, "settlements", choices)
    result = await property_locations("Варна")
    assert result["cities"] == [{"value": "Звездица", "id": 591}]
    assert "Варна" in result["regions"]
    assert (await property_locations())["cities"] == []


async def test_alo_refresh_targets_the_selected_village(monkeypatch):
    from pricewatch.core import property_locations as locations

    async def choices(region):
        return [{"value": "Звездица", "id": 591}]

    monkeypatch.setattr(locations, "settlements", choices)
    adapter = AloBgAdapter()
    urls = []

    async def fetch(url, **kwargs):
        urls.append(url)
        return SimpleNamespace(ok=True, text="", status=200)

    monkeypatch.setattr(adapter, "fetch", fetch)
    monkeypatch.setattr(adapter, "parse_search", lambda *args: [village()])
    assert (
        len(
            [
                item
                async for item in adapter.crawl(
                    None, Filters(region="Варна", city="Звездица", property_type="house")
                )
            ]
        )
        == 1
    )
    assert "region_id=3&location_ids=591" in urls[0]
    assert "location_ids" not in adapter._url(Filters(region="Варна"))


async def test_imot_refresh_uses_oblast_and_settlement_paths(monkeypatch):
    adapter = ImotBgAdapter()
    urls = []

    async def crawl_url(city_slug, segment, filters, empty_first=None):
        urls.append(adapter._list_url(city_slug, segment, 1))
        yield village()

    monkeypatch.setattr(adapter, "_crawl_url", crawl_url)
    _ = [
        item
        async for item in adapter.crawl(
            None, Filters(region="Варна", city="Звездица", property_type="house")
        )
    ]
    assert urls == [
        "https://www.imot.bg/obiavi/prodazhbi/oblast-varna/gr-zvezditsa",
        "https://www.imot.bg/obiavi/prodazhbi/oblast-varna/s-zvezditsa",
    ]


async def test_homes_resolves_native_town_ids_and_disambiguates_regions(monkeypatch):
    from pricewatch.adapters.homes import HomesBgAdapter
    from pricewatch.core.enums import FetchTier
    from pricewatch.scraping.fetcher import FetchResult

    adapter = HomesBgAdapter()

    async def fetch(url, **kwargs):
        import json

        data = (
            {"1356": "Балчик"}
            if "HouseSell" in url
            else {
                "561": "Крумово (област Варна)",
                "3003": "Крумово (област Пловдив)",
            }
        )
        return FetchResult(url, 200, json.dumps(data), FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fetch)
    assert (
        await adapter._resolve_location_id(
            Filters(region="Добрич", city="Балчик", property_type="house")
        )
        == 1356
    )
    assert await adapter._resolve_location_id(Filters(region="Пловдив", city="Крумово")) == 3003
    with pytest.raises(ValueError, match="uniquely resolve"):
        await adapter._resolve_location_id(Filters(city="Крумово"))


async def test_imotinet_uses_native_region_and_settlement_form_ids(monkeypatch):
    import json

    from pricewatch.adapters.imotinet import ImotiNetAdapter
    from pricewatch.core.enums import FetchTier
    from pricewatch.scraping.fetcher import FetchResult

    adapter = ImotiNetAdapter()
    posted = []

    async def fetch(url, **kwargs):
        assert "get_second_descendants_by_wa_id&waid=24" in url
        return FetchResult(url, 200, json.dumps({"+2161": {"title": "гр.Балчик"}}), FetchTier.HTTP)

    async def post(form):
        posted.extend(form)
        url = "https://www.imoti.net/bg/obiavi/r/test123"
        return url, FetchResult(
            url, 200, '<ul class="real-estates"><li>House</li></ul>', FetchTier.HTTP
        )

    monkeypatch.setattr(adapter, "fetch", fetch)
    monkeypatch.setattr(adapter, "_first_page_via_form", post)
    monkeypatch.setattr(
        adapter,
        "parse_search",
        lambda text: [
            RawItem(
                external_id="town-house",
                url="https://www.imoti.net/bg/obiava/1",
                title="Къща",
                city="Добрич област",
                district="гр.Балчик",
                location="Добрич област, гр.Балчик",
                property_type="house",
                price=20000,
            )
        ],
    )
    criteria = Filters(region="Добрич", city="Балчик", property_type="house", max_price_eur=100000)
    items = [item async for item in adapter.crawl(None, criteria)]
    assert len(items) == 1 and items[0].attrs["region"] == "Добрич"
    assert ("world_area_id", "24") in posted
    assert ("second_descendant_id[]", "2161") in posted
    assert ("property_type_id[]", "14") in posted
    assert ("price-range-to", "100000") in posted
    assert matches_location(items[0], "Добрич", "Балчик")


def test_homes_stores_the_town_in_city_instead_of_the_province():
    from pricewatch.adapters.homes import HomesBgAdapter

    item = HomesBgAdapter()._item_from_result(
        {
            "id": 123,
            "type": "hs",
            "viewHref": "/offer/house/hs123",
            "title": "Къща, 100 кв.м",
            "location": "гр.Балчик, Добрич",
            "price": {"value": 50000, "currency": "EUR"},
        }
    )
    assert item.city == "Балчик" and item.district is None
    assert item.attrs["region"] == "Добрич"
    assert matches_location(item, "Добрич", "Балчик")


async def test_homes_detail_preserves_the_same_town_and_region(monkeypatch):
    import json

    from pricewatch.adapters.homes import HomesBgAdapter
    from pricewatch.core.enums import FetchTier
    from pricewatch.scraping.fetcher import FetchResult

    adapter = HomesBgAdapter()

    async def fetch(url, **kwargs):
        state = {
            "data": {
                "offer": {
                    "id": 123,
                    "type": "hs",
                    "title": "Къща, 100 кв.м",
                    "address": {"city": "гр.Балчик, Добрич"},
                }
            }
        }
        html = "<script>window.__PRELOADED_STATE__ = " + json.dumps(state) + ";</script>"
        return FetchResult(url, 200, html, FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fetch)
    item = await adapter.fetch_item("https://www.homes.bg/offer/house/hs123")
    assert item.city == "Балчик" and item.attrs["region"] == "Добрич"


def test_source_cooldown_handles_sqlite_and_timezone_aware_datetimes():
    from datetime import timedelta

    from pricewatch.core.models import Source, utcnow

    source = Source()
    assert not source.in_cooldown
    source.cooldown_until = utcnow() + timedelta(hours=1)
    assert source.in_cooldown
    source.cooldown_until = source.cooldown_until.replace(tzinfo=None)
    assert source.in_cooldown
    source.cooldown_until = (utcnow() - timedelta(hours=1)).replace(tzinfo=None)
    assert not source.in_cooldown
