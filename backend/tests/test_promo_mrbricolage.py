"""Mr. Bricolage promo adapter: real OCC JSON and iPaper flipbook page."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from pricewatch.adapters.promo_mrbricolage import (
    MrBricolagePromoAdapter,
    brochure_slug,
    parse_catalog,
    parse_component,
    parse_period,
    parse_products,
    products_url,
    top_level_categories,
)
from pricewatch.core.enums import FetchTier, SourceKind
from pricewatch.scraping.fetcher import FetchResult

FIXTURES = Path(__file__).parents[1] / "pricewatch/adapters/fixtures"
LINK = "https://catalogs.mr-bricolage.bg/2026/catalog-14/"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_spec() -> None:
    spec = MrBricolagePromoAdapter.spec
    assert spec.slug == "promo_mrbricolage" and spec.kind == SourceKind.CHAIN
    assert MrBricolagePromoAdapter.chains == ("mrbricolage",)


def test_active_brochure_component() -> None:
    comp = parse_component(_read("promo_mrbricolage_brochure.json"))
    assert comp is not None and comp["link"] == LINK
    assert comp["cover"].startswith("https://api.mr-bricolage.bg/medias/banner-cover-K14")
    assert brochure_slug(LINK) == "2026-catalog-14"
    assert parse_component("{}") is None


def test_catalog_validity_and_pages() -> None:
    item = parse_catalog(_read("promo_mrbricolage_catalog.html"), LINK)
    assert item is not None
    assert item.external_id == "2026-catalog-14"
    assert item.page_count == 37
    assert item.valid_from == date(2026, 10, 1) and item.valid_to == date(2026, 10, 21)
    assert item.cover_url and item.cover_url.startswith("https://cdn.ipaper.io/")


def test_parse_period_variants() -> None:
    text = "важат за посочения период (01.10. - 21.10.2026 г.) или до изчерпване"
    assert parse_period([text]) == (date(2026, 10, 1), date(2026, 10, 21))
    assert parse_period(["валидна в периода 20.12. - 05.01.2027 г."]) == (date(2026, 12, 20), date(2027, 1, 5))
    assert parse_period(["нищо"]) == (None, None)


def test_top_level_categories_partition_the_brochure() -> None:
    cats = top_level_categories(_read("promo_mrbricolage_facets.json"))
    assert len(cats) == 11
    assert ("010", "Железария", 21) in cats
    assert sum(c[2] for c in cats) == 1211  # == pagination.totalResults


def test_parse_products_real_category_page() -> None:
    items, pagination = parse_products(
        _read("promo_mrbricolage_products.json"),
        campaign="2026-catalog-14",
        raw_category="Железария",
        valid_from=date(2026, 10, 1),
        valid_to=date(2026, 10, 21),
    )
    assert pagination["totalResults"] == 21 and len(items) == 21
    assert len({i.external_id for i in items}) == 21
    assert all(i.price and i.currency == "EUR" for i in items)
    assert all(i.old_price and i.old_price > i.price for i in items)
    assert all(i.raw_category == "Железария" and i.unit for i in items)
    assert all(i.url.startswith("https://mr-bricolage.bg/") for i in items)
    item = next(i for i in items if i.external_id == "920908:2026-catalog-14")
    assert item.title == "ПОЩЕНСКА КУТИЯ МАРАБУ АТРА"
    assert (item.price, item.old_price, item.unit) == (10.99, 12.78, "БР")
    assert item.image_url.startswith("https://api.mr-bricolage.bg/medias/")


def test_products_url() -> None:
    url = products_url(":price-asc:category:007", 1)
    assert "/categories/allproducts/products/all?" in url
    assert "pageSize=100" in url and "currentPage=1" in url
    assert "query=:price-asc:category:007" in url


async def test_promotions_wiring(monkeypatch) -> None:
    pages = {
        "BricolageActiveBrochureContainerComponent": _read("promo_mrbricolage_brochure.json"),
        "catalogs.mr-bricolage.bg": _read("promo_mrbricolage_catalog.html"),
        "pageSize=1&": _read("promo_mrbricolage_facets.json"),
    }
    calls: list[str] = []

    async def fake_fetch(self, url, **kw):
        calls.append(url)
        body = next((v for k, v in pages.items() if k in url), _read("promo_mrbricolage_products.json"))
        return FetchResult(url, 200, body, FetchTier.HTTP)

    monkeypatch.setattr(MrBricolagePromoAdapter, "fetch", fake_fetch)
    adapter = MrBricolagePromoAdapter()
    items = [i async for i in adapter.promotions()]
    # component + catalog + facets + one page per top-level category (fixture has 1 page)
    assert len(calls) == 3 + 11
    assert len(items) == 21  # same fixture each time; ids dedupe
    assert all(i.valid_to == date(2026, 10, 21) for i in items)
    brochures = [b async for b in adapter.brochures()]
    assert len(brochures) == 1 and brochures[0].page_count == 37
