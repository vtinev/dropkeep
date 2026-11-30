"""IKEA Bulgaria offers adapter: parsing of real ikea.bg pages (captured 2026-10-19)."""

from __future__ import annotations

from datetime import date

import pytest

from pricewatch.adapters.promo_ikea import (
    LAST_CHANCE,
    Campaign,
    IkeaPromoAdapter,
    page_url,
    parse_brochures,
    parse_campaigns,
    parse_listing,
    parse_validity,
)
from pricewatch.core.enums import FetchTier, SourceKind
from pricewatch.scraping.fetcher import FetchResult
from tests.conftest import FIXTURES

FAMILY = Campaign(
    "ikea-family-accessories",
    "-30% на избрани одеяла",
    "https://www.ikea.bg/offers/ikea-family-accessories",
)
LIVING = Campaign(
    "15pct-off-living-room", "15% отстъпка", "https://www.ikea.bg/offers/15pct-off-living-room"
)


def _read(name: str) -> str:
    return (FIXTURES / f"promo_ikea_{name}.html").read_text(encoding="utf-8")


def test_spec() -> None:
    spec = IkeaPromoAdapter.spec
    assert spec.slug == "promo_ikea" and spec.kind == SourceKind.CHAIN
    assert IkeaPromoAdapter.chains == ("ikea",)


def test_campaign_index_keeps_only_offer_campaigns() -> None:
    campaigns = parse_campaigns(_read("offers"))
    slugs = [c.slug for c in campaigns]
    assert slugs == [
        "15pct-off-living-room",
        "ikea-family-accessories",
        "pre-xmas-bazaar",
        "eat-and-save",
        "on-the-go",
    ]
    family = campaigns[1]
    assert family.title == "-30% на избрани одеяла, декоративни възглавници и килими"
    assert family.url == "https://www.ikea.bg/offers/ikea-family-accessories"
    assert family.image_url and family.image_url.endswith(".jpg")


def test_family_price_page() -> None:
    page = parse_listing(_read("family"), FAMILY)
    assert page.tiles == 12 and len(page.items) == 12
    assert page.total == 233
    assert (
        page.ajax_url
        == "https://www.ikea.bg/offers/ikea-family-accessories/?$component=Main%5b1%5d"
    )
    assert (page.valid_from, page.valid_to) == (date(2026, 10, 16), date(2026, 11, 5))
    assert len({i.external_id for i in page.items}) == 12

    item = page.items[0]
    assert item.external_id == "ikea-family-accessories:80629394"
    assert item.title == "FAGEBLÅMME уплътнител за врати и прозорци, 90 см"
    assert item.price == 3.49 and item.old_price == 4.99 and item.currency == "EUR"
    assert item.loyalty == "IKEA Family"
    assert (
        item.url
        == "https://www.ikea.bg/products/fageblamme-uplatnitel-za-vrati-i-prozortsi-90-sm/80629394/"
    )
    assert (
        item.image_url
        == "https://ikeabulgaria.akamaized.net/images/370x370/1/variantimages/80629394/0.JPG"
    )
    assert item.raw_category == "Текстил"
    assert item.raw["category_path"] == ["Текстил", "Килими", "Подложки против подхлъзване"]
    assert item.valid_to == date(2026, 11, 5)
    assert all(i.loyalty == "IKEA Family" and i.old_price > i.price for i in page.items)


def test_strikeout_price_page() -> None:
    page = parse_listing(_read("living_room"), LIVING)
    assert len(page.items) == 12 and page.total == 705
    item = page.items[0]
    assert item.external_id == "15pct-off-living-room:09612675"
    assert item.title == "FAGERBACKEN кресло"
    assert (item.price, item.old_price) == (339.15, 399.0)
    assert item.loyalty is None
    assert item.raw_category == "Столове, табуретки и пейки"


def test_ajax_fragment_inherits_campaign_dates() -> None:
    page = parse_listing(_read("family_pg2"), FAMILY, date(2026, 10, 16), date(2026, 11, 5))
    assert page.tiles == 12 and len(page.items) == 12
    assert page.items[0].external_id == "ikea-family-accessories:10617931"
    assert all(i.valid_to == date(2026, 11, 5) for i in page.items)
    first = {i.external_id for i in parse_listing(_read("family"), FAMILY).items}
    assert first.isdisjoint(i.external_id for i in page.items)


def test_regular_price_tiles_are_skipped() -> None:
    page = parse_listing(_read("on_the_go"), Campaign("on-the-go", "Активни навън", "u"))
    assert page.tiles == 12 and page.items == []


def test_validity_formats() -> None:
    assert parse_validity("валидна от 16 октомври до 05 ноември 2026г.") == (
        date(2026, 10, 16),
        date(2026, 11, 5),
    )
    assert parse_validity("валидно за периода 15 октомври 2026 г. до 29 октомври 2026 г.") == (
        date(2026, 10, 15),
        date(2026, 10, 29),
    )
    assert parse_validity("валидна от 20 декември до 10 януари 2027г.") == (
        date(2026, 12, 20),
        date(2027, 1, 10),
    )
    assert parse_validity("без срок") == (None, None)


def test_brochures() -> None:
    items = parse_brochures(_read("catalogue"))
    assert [b.external_id for b in items] == [
        "Outdoor_living_2026",
        "Office_brochure_2026__1_",
        "Kitchen_Brochure25_1",
    ]
    garden = items[0]
    assert garden.title == "За градината"
    assert garden.pdf_url == "https://www.ikea.bg/files/Buying_guides/BG/26/Outdoor_living_2026.pdf"
    assert garden.url == garden.pdf_url
    assert garden.cover_url and garden.cover_url.endswith("Garden_2026.jpg")
    assert items[1].title == "Офис брошура 2026"


@pytest.mark.asyncio
async def test_promotions_pages_campaigns_without_network(monkeypatch) -> None:
    family_ajax = "https://www.ikea.bg/offers/ikea-family-accessories/?$component=Main%5b1%5d"
    pages = {
        "https://www.ikea.bg/offers/": "offers",
        "https://www.ikea.bg/offers/15pct-off-living-room": "living_room",
        FAMILY.url: "family",
        page_url(family_ajax, 2): "family_pg2",
    }
    requested: list[str] = []

    async def fake_fetch(url: str, **kw) -> FetchResult:
        requested.append(url)
        name = pages.get(url)
        if name is None and "endlessajax" not in url:
            name = "on_the_go"  # a campaign with no discounted tiles
        if name is None:
            return FetchResult(url, 404, "", FetchTier.HTTP)
        return FetchResult(url, 200, _read(name), FetchTier.HTTP)

    adapter = IkeaPromoAdapter()
    monkeypatch.setattr(adapter, "fetch", fake_fetch)
    items = [i async for i in adapter.promotions()]

    assert len(items) == 36  # 12 living room + 12 + 12 family (pages 1-2)
    assert len({i.external_id for i in items}) == 36
    assert LAST_CHANCE.url in requested
    assert page_url(family_ajax, 3) in requested  # paged until the 404
    assert not any("on-the-go/?" in u for u in requested)  # no discounts -> no paging
    assert len(requested) <= 28
    assert adapter.degraded is False
