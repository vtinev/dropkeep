"""BAUHAUS promo adapter: parsing of real captured listing and Publitas pages."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from pricewatch.adapters.promo_bauhaus import (
    PUBLITAS_GROUP,
    BauhausPromoAdapter,
    brochure_dates,
    listing_url,
    parse_listing,
    parse_publitas,
    parse_top_categories,
)
from pricewatch.core.enums import FetchTier
from pricewatch.scraping.fetcher import FetchResult

FIX = Path(__file__).parents[1] / "pricewatch/adapters/fixtures"
FROM, TO = date(2026, 10, 8), date(2026, 10, 21)


def _read(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def test_sale_listing_has_struck_through_prices() -> None:
    items, truncated = parse_listing(
        _read("promo_bauhaus_sale.html"), source="sale", valid_from=FROM, valid_to=TO
    )
    assert len(items) == 30
    assert not truncated
    assert len({i.external_id for i in items}) == len(items)
    assert all(i.chain == "bauhaus" and i.currency == "EUR" for i in items)
    assert all(i.price and i.old_price and i.old_price > i.price for i in items)
    assert all(i.url and i.url.startswith("https://bauhaus.bg/") and "/p/" in i.url for i in items)
    assert all(i.image_url and i.image_url.startswith("https://bauhaus.bg/img/") for i in items)
    assert all(i.raw_category for i in items)
    # Clearance is open-ended unless the card is also in the current brochure.
    assert all((i.valid_to == TO) == i.raw["in_brochure"] for i in items)


def test_known_sale_item_fields() -> None:
    items, _ = parse_listing(_read("promo_bauhaus_sale.html"), source="sale", valid_to=TO)
    item = next(i for i in items if i.raw["id"] == "117086")
    assert item.title == "LED осветително тяло Ledvance Linear Slim RGBW L"
    assert item.price == 35.28 and item.old_price == 45.5
    assert item.description == "4 W, RGBW, 230 lm, дължина 30 см"
    assert item.external_id == "117086"
    assert item.valid_to is None


def test_brochure_listing_items_are_dated_by_the_brochure() -> None:
    items, truncated = parse_listing(
        _read("promo_bauhaus_brochure_kuhnya.html"),
        source="brochure",
        category="Кухня",
        valid_from=FROM,
        valid_to=TO,
    )
    assert len(items) == 19 and not truncated
    assert all(i.raw["in_brochure"] for i in items)
    assert all(i.price and i.valid_from == FROM and i.valid_to == TO for i in items)
    item = next(i for i in items if i.raw["id"] == "15993")
    assert item.title == "Мини кухня комплект Respekta Kitchen Levin"
    assert item.price == 485.0 and item.old_price is None
    assert item.raw_category == "Мини кухни"
    assert item.external_id == "15993-20261021"


def test_top_categories_come_from_the_embedded_tree() -> None:
    cats = parse_top_categories(_read("promo_bauhaus_sale.html"))
    assert len(cats) == 16
    assert {"id": 721, "name": "Кухня", "url": "/kuhnya/c/721"} in cats
    assert listing_url("/kuhnya/c/721", in_brochure=True) == (
        "https://bauhaus.bg/kuhnya/c/721/filter/in_brochure/1/page/30"
    )


def test_publitas_brochure() -> None:
    brochure = parse_publitas(_read("promo_bauhaus_publitas.html"))
    assert brochure is not None
    assert brochure.external_id == "3416190"
    assert brochure.title == "BAUHAUS България - 08.10.2026 - 21.10.2026"
    assert brochure.url == "https://view.publitas.com/bauhaus-bulgaria/08-10-2026-21-10-2026/"
    assert brochure.page_count == 32
    assert (brochure.valid_from, brochure.valid_to) == (FROM, TO)
    assert brochure.cover_url and brochure.cover_url.startswith("https://view.publitas.com/screenshots")
    assert brochure.pdf_url is None
    assert brochure_dates("08-10-2026-21-10-2026") == (FROM, TO)


@pytest.mark.asyncio
async def test_promotions_dedupes_and_dates_from_brochure(monkeypatch) -> None:
    adapter = BauhausPromoAdapter()
    calls: list[str] = []

    async def fake_fetch(url: str, **kw) -> FetchResult:
        calls.append(url)
        if url == PUBLITAS_GROUP:
            body = _read("promo_bauhaus_publitas.html")
        elif "/razprodazhba/" in url:
            body = _read("promo_bauhaus_sale.html")
        elif "/kuhnya/" in url:
            body = _read("promo_bauhaus_brochure_kuhnya.html")
        else:
            body = "<html><body></body></html>"
        return FetchResult(url, 200, body, FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fake_fetch)
    items = [i async for i in adapter.promotions()]
    assert len(items) == 30 + 19
    assert len({i.raw["id"] for i in items}) == len(items)
    assert all(i.valid_to == TO for i in items if i.raw["source"] == "brochure")
    assert len(calls) == 2 + 15  # Publitas + clearance + every top category except clearance
    assert not adapter.degraded

    brochures = [b async for b in adapter.brochures()]
    assert [b.external_id for b in brochures] == ["3416190"]
