"""HomeMax promo adapter: real brochure list, brochure-products and hot-offers pages."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from pricewatch.adapters.promo_homemax import (
    HomeMaxPromoAdapter,
    current_brochure,
    hot_page_count,
    parse_brochures,
    parse_cards,
    parse_categories,
    parse_period,
)
from pricewatch.core.enums import FetchTier, SourceKind
from pricewatch.scraping.fetcher import FetchResult

FIXTURES = Path(__file__).parents[1] / "pricewatch/adapters/fixtures"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_spec() -> None:
    spec = HomeMaxPromoAdapter.spec
    assert spec.slug == "promo_homemax" and spec.kind == SourceKind.CHAIN
    assert spec.base_url == "https://www.home-max.bg"
    assert HomeMaxPromoAdapter.chains == ("homemax",)


def test_parse_period() -> None:
    assert parse_period("За периода 07.10 - 03.11.2026") == (date(2026, 10, 7), date(2026, 11, 3))
    assert parse_period("За периода 22.12 - 05.01.2027") == (date(2026, 12, 22), date(2027, 1, 5))
    assert parse_period("") == (None, None)


def test_parse_brochures() -> None:
    items = parse_brochures(_read("promo_homemax_brochures.html"))
    assert len(items) == 10
    assert len({b.external_id for b in items}) == 10
    first = items[0]
    assert first.external_id == "oktomvri-2026" and first.title == "Октомври 2026"
    assert first.url == "https://www.home-max.bg/home-max-brochures/oktomvri-2026/"
    assert first.pdf_url and first.pdf_url.endswith(".pdf?v=19.59")
    assert first.cover_url and first.cover_url.startswith("https://www.home-max.bg/static/")
    assert (first.valid_from, first.valid_to) == (date(2026, 10, 7), date(2026, 11, 3))
    assert all(b.pdf_url and b.valid_to for b in items)
    assert current_brochure(items, date(2026, 10, 19)) is first
    assert current_brochure(items, date(2026, 9, 20)).external_id == "septemvri-2-2026"


def test_top_level_categories_of_brochure_products() -> None:
    cats = parse_categories(_read("promo_homemax_brochure_products.html"))
    labels = [label for _, label in cats]
    assert labels[:3] == ["Баня", "Кухня", "Електроуреди и отопление"]
    assert "Двор и градина" in labels and len(cats) == 9
    assert all("/home-max-brochures/oktomvri-2026/products/" in url for url, _ in cats)


def test_parse_category_cards() -> None:
    items = parse_cards(
        _read("promo_homemax_category.html"),
        campaign="oktomvri-2026",
        raw_category="Подови настилки",
    )
    assert len(items) == 19
    assert len({i.external_id for i in items}) == 19
    assert all(i.price and i.currency == "EUR" and i.image_url and i.url for i in items)
    item = next(i for i in items if i.external_id == "275204:oktomvri-2026")
    assert item.title == "Балатум Modern Touch Relic 3 - 4 м"
    assert (item.price, item.old_price) == (6.99, 9.71)
    assert item.unit == "квадратен метър"
    assert item.raw_category == "Подови настилки"
    assert item.url == "https://www.home-max.bg/balatum-modern-touch-relic-3-4-m/"


def test_parse_hot_offers() -> None:
    html = _read("promo_homemax_hot.html")
    items = parse_cards(html, campaign="hot-offers")
    assert len(items) == 16 and hot_page_count(html) == 10
    item = next(i for i in items if i.raw["product_id"] == "258619")
    assert (item.price, item.old_price, item.unit) == (0.6, 0.86, "бройка")
    assert item.discount_pct is None  # old price present, so the % is derivable
    assert item.raw["discount_label"] == "30%"


async def test_promotions_wiring(monkeypatch) -> None:
    calls: list[str] = []

    async def fake_fetch(self, url, **kw):
        calls.append(url)
        if url.endswith("/home-max-brochures/"):
            body = _read("promo_homemax_brochures.html")
        elif url.endswith("/oktomvri-2026/products/"):
            body = _read("promo_homemax_brochure_products.html")
        elif "pCount=" in url:
            body = _read("promo_homemax_category.html")
        else:
            body = _read("promo_homemax_hot.html")
        return FetchResult(url, 200, body, FetchTier.HTTP)

    monkeypatch.setattr(HomeMaxPromoAdapter, "fetch", fake_fetch)
    adapter = HomeMaxPromoAdapter()
    items = [i async for i in adapter.promotions()]
    # list + products root + 9 categories + 10 hot-offer pages
    assert len(calls) == 2 + 9 + 10
    category_ids = {i.raw["product_id"] for i in parse_cards(_read("promo_homemax_category.html"), campaign="x")}
    hot_ids = {i.raw["product_id"] for i in parse_cards(_read("promo_homemax_hot.html"), campaign="x")}
    # A product in both the brochure and hot offers is yielded once, as a brochure item.
    assert len(items) == len(category_ids | hot_ids) == 34
    assert len({i.external_id for i in items}) == len(items)
    brochure_items = [i for i in items if i.external_id.endswith(":oktomvri-2026")]
    assert all(i.valid_to == date(2026, 11, 3) for i in brochure_items)
    assert not adapter.degraded
