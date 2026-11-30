"""Kaufland promotions adapter over real kaufland.bg pages captured 2026-10-19 (no network).

The offers fixture is the live page's OfferTemplate SSR JSON with each
category cut to its first offers (plus a few chosen real records), since the
full page is ~4 MB.
"""

from __future__ import annotations

import json
from datetime import date

from pricewatch.adapters.promo_kaufland import (
    NEXT_WEEK_URL,
    OFFERS_URL,
    KauflandPromoAdapter,
    extract_offer_template,
    has_next_week,
    parse_brochures,
    parse_offers,
)
from pricewatch.adapters.promo_lidl import parse_schwarz_flyer, schwarz_flyer_url
from pricewatch.core.enums import FetchTier
from pricewatch.scraping.fetcher import FetchResult
from tests.conftest import FIXTURES as FIX


def _read(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def _offers() -> dict:
    return {i.external_id: i for i in parse_offers(_read("promo_kaufland_offers.html"))}


def test_offer_page_sanity() -> None:
    items = parse_offers(_read("promo_kaufland_offers.html"))
    assert len(items) == 110
    assert len({i.external_id for i in items}) == len(items)
    assert all(i.chain == "kaufland" and i.currency == "EUR" for i in items)
    assert all(i.price and i.price > 0 for i in items)
    assert all(i.valid_from and i.valid_to for i in items)
    assert all(i.raw_category for i in items)
    assert all(i.image_url and i.image_url.startswith("https://") for i in items)
    assert sum(1 for i in items if i.old_price) >= 70
    assert sum(1 for i in items if i.loyalty == "Kaufland Card") >= 5


def test_known_offer() -> None:
    cashew = _offers()["20261019000000.20733622.BG.1000.0000035768"]
    assert cashew.title == "K-Classic Кашу сурово"
    assert cashew.brand == "K-Classic"
    assert (cashew.price, cashew.old_price) == (2.99, 3.57)
    assert cashew.unit == "200 г"
    assert cashew.raw_category == "Плодове и зеленчуци"
    assert (cashew.valid_from, cashew.valid_to) == (date(2026, 10, 19), date(2026, 10, 25))
    assert cashew.loyalty is None


def test_card_only_offer_uses_card_price() -> None:
    coffee = _offers()["20261019000000.20966001.BG.1000.0000034986"]
    assert coffee.title == "MELITTA Кафе на зърна Originals различни видове"
    assert (coffee.price, coffee.old_price) == (15.99, 24.99)
    assert coffee.loyalty == "Kaufland Card"


def test_public_price_with_better_card_price() -> None:
    pork = _offers()["20261019000000.00100060.BG.1000.0000035768"]
    assert (pork.price, pork.old_price) == (6.49, 8.18)
    assert pork.loyalty is None  # 6,49 € is open to everyone
    assert pork.raw["card_price"] == 5.89
    assert pork.description.startswith("С Kaufland Card: 5,89 €")


def test_theme_offer_dates_and_main_category() -> None:
    offers = _offers()
    # Listed under the main group and the "Вкус от България" theme: the main
    # group wins as the category label.
    assert (
        offers["20261019000000.20283944.BG.1000.0000035768"].raw_category == "Плодове и зеленчуци"
    )
    # A "Супер уикенд  21.10.2026 - 24.10.2026" deal is valid Wed-Sat only.
    weekend = offers["20261021000000.20213872.BG.1000.0000035010"]
    assert weekend.title == "Davidoff Кафе на зърна различни видове"
    assert weekend.raw_category == "Супер уикенд"
    assert (weekend.valid_from, weekend.valid_to) == (date(2026, 10, 21), date(2026, 10, 24))
    # Group discounts have no title of their own; it is built from the detail text.
    group = offers["20261021000000.20865434.BG.1000.0000035010"]
    assert group.title == "-25% отстъпка с KAUFLAND CARD XTRA на всички кафета Davidoff"


def test_week_data() -> None:
    props = extract_offer_template(_read("promo_kaufland_offers.html"))
    assert props and props["weekData"]["currentWeekDates"][0] == "2026-10-19"
    assert not has_next_week(props)
    assert has_next_week({"weekData": {"nextWeekDates": ["2026-10-26"]}})
    assert parse_offers("<html><body>no island</body></html>") == []


def test_brochures() -> None:
    brochures = parse_brochures(_read("promo_kaufland_brochures.html"))
    assert len(brochures) == 5
    assert len({b.external_id for b in brochures}) == 5
    assert all(b.pdf_url and b.pdf_url.endswith(".pdf") for b in brochures)
    assert all(b.url.startswith("https://leaflets.kaufland.com/bg-BG/") for b in brochures)
    assert all(b.cover_url and "rs:fit:666" in b.cover_url for b in brochures)
    current = brochures[0]
    assert current.title == "Актуална брошура"
    assert current.external_id == "01a10c3d-3d9e-71d4-a166-b7005d4ddbbb"
    assert (current.valid_from, current.valid_to) == (date(2026, 10, 19), date(2026, 10, 25))
    budget = brochures[1]
    assert budget.title == "Грижа за бюджета"
    assert (budget.valid_from, budget.valid_to) == (date(2026, 6, 8), date(2026, 12, 6))
    flyer = parse_schwarz_flyer(json.loads(_read("promo_kaufland_flyer.json")))
    assert flyer and flyer["page_count"] == 4


class _FakeFetch:
    def __init__(self, pages: dict[str, str]) -> None:
        self.pages = pages
        self.calls: list[str] = []

    async def __call__(self, url: str, **kw) -> FetchResult:
        self.calls.append(url)
        body = self.pages.get(url)
        if body is None:
            return FetchResult(url, 404, "", FetchTier.HTTP)
        return FetchResult(url, 200, body, FetchTier.HTTP)


async def test_promotions_single_request_when_no_next_week() -> None:
    adapter = KauflandPromoAdapter()
    fake = _FakeFetch({OFFERS_URL: _read("promo_kaufland_offers.html")})
    adapter.fetch = fake  # type: ignore[method-assign]
    items = [i async for i in adapter.promotions()]
    assert len(items) == 110
    assert fake.calls == [OFFERS_URL]
    assert not adapter.degraded


async def test_promotions_follow_next_week_when_published() -> None:
    page = _read("promo_kaufland_offers.html").replace(
        '"nextWeekDates": []', '"nextWeekDates": ["2026-10-26"]'
    )
    assert page != _read("promo_kaufland_offers.html")
    adapter = KauflandPromoAdapter()
    fake = _FakeFetch({OFFERS_URL: page, NEXT_WEEK_URL: page})
    adapter.fetch = fake  # type: ignore[method-assign]
    items = [i async for i in adapter.promotions()]
    assert fake.calls == [OFFERS_URL, NEXT_WEEK_URL]
    assert len(items) == 110  # same ids are not repeated


async def test_promotions_degraded_on_markup_drift() -> None:
    adapter = KauflandPromoAdapter()
    adapter.fetch = _FakeFetch({OFFERS_URL: "<html><body>new frontend</body></html>"})  # type: ignore[method-assign]
    assert [i async for i in adapter.promotions()] == []
    assert adapter.degraded


async def test_brochures_add_page_count() -> None:
    adapter = KauflandPromoAdapter()
    fake = _FakeFetch(
        {
            "https://www.kaufland.bg/broshuri.html": _read("promo_kaufland_brochures.html"),
            schwarz_flyer_url("BG_bg_leaflet1_1000_BG27-FL1", "1000"): _read(
                "promo_kaufland_flyer.json"
            ),
        }
    )
    adapter.fetch = fake  # type: ignore[method-assign]
    brochures = [b async for b in adapter.brochures()]
    assert len(brochures) == 5 and len(fake.calls) == 6
    assert next(b for b in brochures if b.title == "Грижа за бюджета").page_count == 4
    assert brochures[0].page_count is None  # API miss is harmless
