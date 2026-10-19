"""ALO.bg adapter: real-page parsing, URL building and crawl wiring."""

from __future__ import annotations

from pathlib import Path

import pytest

from pricewatch.adapters._bg_realestate import SUPPORTED_CITIES
from pricewatch.adapters.alo import CITY_IDS, AloBgAdapter
from pricewatch.core.enums import FetchTier
from pricewatch.core.schemas import Filters
from pricewatch.scraping.fetcher import FetchResult

FIXTURE = Path(__file__).parents[1] / "pricewatch/adapters/fixtures/alo_search.html"


def _html() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def test_parse_search_reads_the_real_varna_page() -> None:
    items = AloBgAdapter().parse_search(_html(), "apartment")
    assert len(items) >= 25
    assert len({i.external_id for i in items}) == len(items)
    assert all(i.price and i.currency == "EUR" for i in items)
    assert sum(1 for i in items if i.area_m2) >= 25
    assert all(i.city == "Варна" for i in items)
    assert all(i.url.startswith("https://www.alo.bg/") for i in items)
    assert all(i.image_url and i.image_url.startswith("https://www.alo.bg/user_files/") for i in items)
    assert all(i.property_type == "apartment" for i in items)
    assert sum(1 for i in items if i.rooms) >= 25


def test_promoted_listtop_card_fields() -> None:
    item = next(i for i in AloBgAdapter().parse_search(_html()) if i.external_id == "11198385")
    assert item.price == 379000 and item.currency == "EUR"
    assert item.area_m2 == 195
    assert item.rooms == 5  # "Многостаен апартамент"
    assert item.floor == 5 and item.year_built == 2005
    assert (item.city, item.district) == ("Варна", "Център")
    assert item.seller == "Станислав"
    assert item.description and item.description.startswith("ПЕНТХАУС")
    assert item.url.endswith("-11198385")


def test_regular_listvip_card_fields() -> None:
    item = next(i for i in AloBgAdapter().parse_search(_html()) if i.external_id == "10745566")
    assert item.price == 155000
    assert item.area_m2 == 65 and item.rooms == 2
    assert item.floor == 5 and item.year_built == 2010
    assert item.city == "Варна"
    assert item.district == "к.к. Св. Св. Константин и Елена"
    assert item.seller == "Прима Имоти Варна"
    assert item.image_url == (
        "https://www.alo.bg/user_files/p/primaimoti/10745566_141524835_medium.jpg"
    )
    assert item.description and "двустаен" in item.description


def test_fixture_covers_both_card_styles() -> None:
    html = _html()
    assert 'class="listtop-item' in html and 'class="listvip-item' in html
    ids = {i.external_id for i in AloBgAdapter().parse_search(html)}
    assert {"11198385", "10745566"} <= ids


def test_card_variants_bgn_currency_house_floor_and_utilities() -> None:
    adapter = AloBgAdapter()
    house = adapter.parse_search(
        """<div class="listvip-item" id="adrows_7"><div class="listvip-item-header">
        <a href="/kashta-7"><h3 class="listvip-item-title">Етаж от къща</h3></a>
        <div class="listvip-item-address"><i>Гагарин, Пловдив</i></div></div>
        <span class="ads-params-multi" title="Цена"><span class="ads-param-name">Цена</span>: 250 000 лв.</span>
        <span class="ads-params-multi" title="Етажност">Етажност: Етаж от къща</span>
        <span class="ads-params-multi" title="РЗП">1 200 кв.м РЗП</span>
        <span class="ads-params-multi" title="Ток">С ток</span>
        <span class="ads-params-multi" title="Вода">Без вода</span></div>""",
        "house",
    )[0]
    assert house.price == 250000 and house.currency == "BGN"
    assert house.property_type == "house_floor"
    assert house.area_m2 == 1200
    assert (house.city, house.district) == ("Пловдив", "Гагарин")
    assert house.attrs["has_electricity"] is True and house.attrs["has_water"] is False


def test_url_builder_city_type_page_and_price() -> None:
    adapter = AloBgAdapter()
    filters = Filters(city="Варна", property_type="apartment")
    assert adapter._url(filters) == (
        "https://www.alo.bg/obiavi/imoti-prodajbi/apartamenti-stai/?region_id=3&location_ids=554"
    )
    assert adapter._url(filters, page=3).endswith("location_ids=554&page=3")
    houses = Filters(city="гр. София", property_type="house", max_price_eur=200000)
    assert adapter._url(houses, page=2) == (
        "https://www.alo.bg/obiavi/imoti-prodajbi/kashti-vili/"
        "?region_id=22&location_ids=4342&price=_200000_EUR&page=2"
    )
    plots = Filters(city="Пловдив", property_type="plot", min_price_eur=10000)
    assert "/parceli-za-zastroiavane-investicionni-proekti/?region_id=16&location_ids=3333" in (
        adapter._url(plots)
    )
    assert adapter._url(plots).endswith("&price=10000__EUR")
    with pytest.raises(ValueError):
        adapter._url(Filters(city="Атлантида"))


def test_every_supported_city_has_alo_ids() -> None:
    assert {c.lower() for c in SUPPORTED_CITIES} == set(CITY_IDS)


def _stub(adapter: AloBgAdapter, pages: dict[int, str], calls: list[str]) -> None:
    async def fetch(url: str, **_kw) -> FetchResult:
        calls.append(url)
        page = int(url.rsplit("page=", 1)[1]) if "page=" in url else 1
        body = pages.get(page, "")
        return FetchResult(url=url, status=200 if body else 404, text=body, tier=FetchTier.HTTP)

    adapter.fetch = fetch  # type: ignore[method-assign]


async def test_crawl_without_query_fetches_pages_and_dedupes() -> None:
    adapter = AloBgAdapter()
    calls: list[str] = []
    # Page 2 repeats page 1 entirely (promoted ads re-shown): nothing new is yielded.
    _stub(adapter, {1: _html(), 2: _html()}, calls)
    filters = Filters(city="Варна", property_type="apartment", max_pages=3, limit=200)
    items = [i async for i in adapter.crawl(None, filters)]
    assert len(items) == 30
    assert calls[0].endswith("region_id=3&location_ids=554")
    assert calls[1].endswith("&page=2")
    assert len(calls) == 2  # stops once a page brings nothing new
    assert not adapter.degraded


async def test_crawl_respects_limit_and_price_filters() -> None:
    adapter = AloBgAdapter()
    calls: list[str] = []
    _stub(adapter, {1: _html()}, calls)
    filters = Filters(city="Варна", property_type="apartment", max_price_eur=150000, limit=5)
    items = [i async for i in adapter.crawl(None, filters)]
    assert 0 < len(items) <= 5
    assert all(i.price is not None and i.price <= 150000 for i in items)
    assert "price=_150000_EUR" in calls[0]


async def test_crawl_marks_degraded_when_first_page_fails() -> None:
    adapter = AloBgAdapter()
    calls: list[str] = []
    _stub(adapter, {}, calls)
    items = [i async for i in adapter.crawl(None, Filters(city="Варна", property_type="apartment"))]
    assert items == [] and adapter.degraded and len(calls) == 1


async def test_crawl_without_type_covers_default_categories() -> None:
    adapter = AloBgAdapter()
    calls: list[str] = []
    _stub(adapter, {}, calls)
    _ = [i async for i in adapter.crawl(None, Filters(city="Бургас", max_pages=1))]
    assert [c.split("/obiavi/imoti-prodajbi/")[1].split("/")[0] for c in calls] == [
        "apartamenti-stai",
        "kashti-vili",
        "parceli-za-zastroiavane-investicionni-proekti",
    ]


async def test_search_guesses_city_and_type_from_query() -> None:
    adapter = AloBgAdapter()
    calls: list[str] = []
    _stub(adapter, {}, calls)
    _ = [i async for i in adapter.search("къща във Варна", Filters(max_pages=1))]
    assert calls == [
        "https://www.alo.bg/obiavi/imoti-prodajbi/kashti-vili/?region_id=3&location_ids=554"
    ]
