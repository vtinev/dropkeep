"""Facebook Marketplace has no country-wide search: an unknown location falls
back to San Francisco, so PriceWatch searches named Bulgarian cities."""

import json

from pricewatch.adapters import facebook
from pricewatch.adapters.facebook import FacebookMarketplaceAdapter, in_bulgaria
from pricewatch.config import settings
from pricewatch.core.enums import FetchTier
from pricewatch.core.schemas import Filters
from pricewatch.scraping.fetcher import FetchResult


def _page(*places: tuple[str, str]) -> str:
    nodes = [
        {
            "marketplace_listing_title": f"Bike {n}",
            "story_url": f"https://www.facebook.com/marketplace/item/{n}/",
            "listing_price": {"formatted_amount": "100 €", "currency": "EUR"},
            "location_text": {"text": place},
        }
        for n, place in places
    ]
    return f'<script type="application/json">{json.dumps({"require": nodes}, ensure_ascii=False)}</script>'


def test_city_slugs():
    slug = FacebookMarketplaceAdapter._location_slug
    assert slug("Варна") == "varna" and slug("гр. Стара Загора") == "stara-zagora"
    assert slug("Несебър") == "nesebar" and slug("Габрово") == "gabrovo"


def test_bulgarian_locations():
    assert in_bulgaria("Варна") and in_bulgaria("София, Лозенец") and in_bulgaria("Plovdiv")
    assert in_bulgaria(None)
    assert not in_bulgaria("San Francisco") and not in_bulgaria("Oakland, CA")


async def test_no_city_searches_several_bulgarian_cities_and_drops_foreign_items(monkeypatch):
    monkeypatch.setattr(settings, "facebook_cities", "sofia, varna")
    adapter = FacebookMarketplaceAdapter()
    pages = {
        "sofia": _page(("1", "София"), ("2", "San Francisco")),
        "varna": _page(("1", "София"), ("3", "Варна")),
    }
    urls: list[str] = []

    async def fake_fetch(url, **_):
        urls.append(url)
        city = url.split("/marketplace/")[1].split("/")[0]
        return FetchResult(url=url, status=200, text=pages[city], tier=FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fake_fetch)
    items = [i async for i in adapter.search("bike", Filters())]
    assert [i.external_id for i in items] == ["1", "3"]  # no US item, no duplicate
    assert [u.split("/marketplace/")[1].split("/")[0] for u in urls] == ["sofia", "varna"]
    assert "bulgaria" not in "".join(urls)

    urls.clear()
    assert [i.external_id async for i in adapter.search("bike", Filters(city="Варна"))] == [
        "1",
        "3",
    ]
    assert len(urls) == 1 and "/marketplace/varna/" in urls[0]


def test_property_sales_use_plain_search_with_bulgarian_words():
    # Logged out, /propertyforsale/ ignores the city and shows San Francisco.
    adapter = facebook.FacebookRealEstateAdapter()
    url = adapter._search_url("", Filters(city="Варна", property_type="house"))
    assert url.startswith("https://www.facebook.com/marketplace/varna/search/?query=")
    assert "query=%D0%BA%D1%8A%D1%89%D0%B0" in url  # къща
    assert "query=%D0%B8%D0%BC%D0%BE%D1%82" in adapter._search_url("", Filters())  # имот
    assert "query=%D0%B2%D0%B8%D0%BB%D0%B0" in adapter._search_url("villa", Filters())  # вила
    assert "/propertyrentals/" in adapter._search_url("под наем", Filters(city="Варна"))


async def test_property_sales_skip_rentals(monkeypatch):
    adapter = facebook.FacebookRealEstateAdapter()
    page = _page(("1", "Варна"), ("2", "Варна")).replace("Bike 2", "Апартамент под наем")

    async def fake_fetch(url, **_):
        return FetchResult(url=url, status=200, text=page, tier=FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fake_fetch)
    assert [i.external_id async for i in adapter.search("", Filters(city="Варна"))] == ["1"]
    assert [i.external_id async for i in adapter.search("наем", Filters(city="Варна"))] == [
        "1",
        "2",
    ]


async def test_small_town_uses_regional_anchor_and_filters_nearby_results(monkeypatch):
    from urllib.parse import parse_qs, urlparse

    adapter = facebook.FacebookRealEstateAdapter()
    urls = []

    async def choices(region):
        assert region == "Добрич"
        return [{"value": "Балчик", "id": 100}]

    async def fetch(url, **kwargs):
        urls.append(url)
        return FetchResult(
            url, 200, _page(("1", "Балчик"), ("2", "Варна"), ("3", "Balchik")), FetchTier.HTTP
        )

    monkeypatch.setattr(facebook, "settlements", choices)
    monkeypatch.setattr(adapter, "fetch", fetch)
    items = [
        item
        async for item in adapter.search(
            "", Filters(region="Добрич", city="Балчик", property_type="house")
        )
    ]
    assert [item.external_id for item in items] == ["1", "3"]
    assert "/marketplace/dobrich/search/" in urls[0]
    assert parse_qs(urlparse(urls[0]).query)["query"] == ["къща Балчик"]
    assert all(item.attrs["region"] == "Добрич" for item in items)
    assert all(item.city == "Балчик" for item in items)


async def test_missing_facebook_data_explains_session_failure(monkeypatch):
    import pytest

    adapter = facebook.FacebookRealEstateAdapter()

    async def fetch(url, **kwargs):
        return FetchResult(url, 200, "<title>Facebook</title>", FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fetch)
    with pytest.raises(RuntimeError, match="signed-in Facebook session"):
        _ = [item async for item in adapter.search("", Filters(city="Варна"))]
