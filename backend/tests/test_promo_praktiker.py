"""Praktiker promo adapter: real OCC search page and Offerista brochure viewer."""

from __future__ import annotations

from datetime import date
from urllib.parse import parse_qs, urlparse

from pricewatch.adapters.promo_praktiker import (
    PraktikerPromoAdapter,
    campaign_from_url,
    parse_brochure,
    parse_search,
    search_url,
)
from pricewatch.core.enums import FetchTier, SourceKind
from pricewatch.scraping.fetcher import FetchResult
from tests.conftest import FIXTURES


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_spec() -> None:
    spec = PraktikerPromoAdapter.spec
    assert spec.slug == "promo_praktiker" and spec.kind == SourceKind.CHAIN
    assert PraktikerPromoAdapter.chains == ("praktiker",)


def test_search_url_carries_category_and_storefront_fields() -> None:
    qs = parse_qs(urlparse(search_url("weekly-offers", 3)).query)
    assert qs["categoryCode"] == ["weekly-offers"]
    assert qs["query"] == [":relevance:allCategories:weekly-offers"]
    assert qs["currentPage"] == ["3"] and qs["pageSize"] == ["92"]
    assert qs["fields"][0].startswith("products(DEFAULT,")


def test_campaign_dates_from_category_url() -> None:
    assert campaign_from_url("/PredefinedProductList/13-10-2026-19-10-2026/c/weekly-offers") == (
        "13-10-2026-19-10-2026",
        date(2026, 10, 13),
        date(2026, 10, 19),
    )
    assert campaign_from_url("/c/Promotions") == (None, None, None)


def test_parse_search_reads_the_real_promotions_page() -> None:
    items, pagination = parse_search(_read("promo_praktiker_promotions.json"))
    assert pagination["totalResults"] == 1289 and pagination["totalPages"] == 15
    assert len(items) == 92
    assert len({i.external_id for i in items}) == len(items)
    assert all(i.price and i.currency == "EUR" for i in items)
    assert all(i.url and i.url.startswith("https://praktiker.bg/bg/") for i in items)
    assert all(
        i.image_url and i.image_url.startswith("https://api.praktiker.bg/medias/") for i in items
    )
    assert all(i.raw_category for i in items)
    assert all(
        i.valid_from == date(2026, 10, 1) and i.valid_to == date(2026, 10, 21) for i in items
    )
    assert all(i.old_price is None for i in items)  # the listing publishes the promo price only


def test_known_item_fields() -> None:
    items, _ = parse_search(_read("promo_praktiker_promotions.json"))
    item = next(i for i in items if i.raw["code"] == "468481")
    assert item.external_id == "468481:01-10-2026-21-10-2026"
    assert item.title == "ЕТАЖЕРКА ЗА БАНЯ METALTEX VIVA"
    assert item.price == 20.99
    assert item.raw_category == "Етажерки"
    assert item.url == "https://praktiker.bg/bg/Etazherki/ETAZhERKA-ZA-BANYa-METALTEX-VIVA/p/468481"


def test_promotion_codes_without_gift_text_leave_description_empty() -> None:
    # The API returns potentialPromotions as bare codes; no gift text to show.
    items, _ = parse_search(_read("promo_praktiker_promotions.json"))
    assert all(i.description is None for i in items)


def test_empty_payload_is_safe() -> None:
    assert parse_search("{}") == ([], {})
    assert parse_search("not json") == ([], {})


def test_parse_brochure() -> None:
    item = parse_brochure(_read("promo_praktiker_brochure.html"))
    assert item is not None
    assert item.external_id == "offerista-6271027"
    assert item.title == "Предложения от Практикер с валидност до 21.10.2026"
    assert item.page_count == 26
    assert item.valid_from == date(2026, 10, 1) and item.valid_to == date(2026, 10, 21)
    assert item.cover_url == "https://media.marktjagd.com/20667052_400x563.webp"
    assert parse_brochure("<html></html>") is None


async def test_promotions_pages_each_listing(monkeypatch) -> None:
    page = _read("promo_praktiker_promotions.json")
    calls: list[str] = []

    async def fake_fetch(self, url, **kw):
        calls.append(url)
        assert kw["headers"]["Accept"] == "application/json"
        return FetchResult(url, 200, page, FetchTier.HTTP)

    monkeypatch.setattr(PraktikerPromoAdapter, "fetch", fake_fetch)
    adapter = PraktikerPromoAdapter()
    items = [i async for i in adapter.promotions()]
    # Same fixture on every page: each listing pages to totalPages (15), items dedupe.
    assert len(calls) == 30
    assert len(items) == 92 and not adapter.degraded


async def test_brochure_portal_fallback_does_not_mark_adapter_degraded(monkeypatch) -> None:
    portal_html = (
        '<!DOCTYPE html><html lang="bg-BG"><head>'
        '<meta property="og:title" content="Broshura.bg" />'
        '<link rel="stylesheet" href="https://www.broshura.bg/build/home.css">'
        '</head><body class="is-layout-default"></body></html>'
    )

    async def fake_fetch(self, url, **kw):
        return FetchResult(url, 200, portal_html, FetchTier.HTTP)

    monkeypatch.setattr(PraktikerPromoAdapter, "fetch", fake_fetch)
    adapter = PraktikerPromoAdapter()
    assert [b async for b in adapter.brochures()] == []
    assert not adapter.degraded


async def test_brochure_whitelabel_markup_drift_marks_adapter_degraded(monkeypatch) -> None:
    drifted_html = '<html><body class="is-layout-whitelabel"><main></main></body></html>'

    async def fake_fetch(self, url, **kw):
        return FetchResult(url, 200, drifted_html, FetchTier.HTTP)

    monkeypatch.setattr(PraktikerPromoAdapter, "fetch", fake_fetch)
    adapter = PraktikerPromoAdapter()
    assert [b async for b in adapter.brochures()] == []
    assert adapter.degraded


async def test_promotions_mid_pagination_failure_marks_adapter_degraded(monkeypatch) -> None:
    page0 = _read("promo_praktiker_promotions.json")

    async def fake_fetch(self, url, **kw):
        if "currentPage=0" in url:
            return FetchResult(url, 200, page0, FetchTier.HTTP)
        return FetchResult(url, 503, "", FetchTier.HTTP)

    monkeypatch.setattr(PraktikerPromoAdapter, "fetch", fake_fetch)
    adapter = PraktikerPromoAdapter()
    items = [i async for i in adapter.promotions()]
    assert len(items) == 92
    assert adapter.degraded
