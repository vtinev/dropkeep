"""Lidl promotions adapter over real lidl.bg pages captured 2026-10-19 (no network)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from pricewatch.adapters.promo_lidl import (
    LidlPromoAdapter,
    ddmm_range,
    flyer_identifier,
    merge_flyer,
    parse_brochure_overview,
    parse_campaign,
    parse_campaign_links,
    parse_schwarz_flyer,
    schwarz_flyer_url,
)
from pricewatch.core.enums import FetchTier
from pricewatch.scraping.fetcher import FetchResult

FIX = Path(__file__).parents[1] / "pricewatch/adapters/fixtures"
TODAY = date(2026, 10, 19)


def _read(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def test_home_page_links_every_campaign_once() -> None:
    links = parse_campaign_links(_read("promo_lidl_home.html"))
    assert len(links) == 18
    assert len(set(links)) == len(links)
    assert all(u.startswith("https://www.lidl.bg/c/") for u in links)
    assert "https://www.lidl.bg/c/aktsiya/a10104729" in links
    assert "https://www.lidl.bg/c/lidl-plus-promotsii/a10039565" in links
    # Content pages (/c/.../s<id>) are not campaigns.
    assert not any("/s100" in u for u in links)


def test_campaign_page_items() -> None:
    items = parse_campaign(_read("promo_lidl_aktsiya.html"))
    assert len(items) == 31
    assert len({i.external_id for i in items}) == len(items)
    assert all(i.chain == "lidl" and i.currency == "EUR" for i in items)
    assert all(i.price and i.price > 0 for i in items)
    assert all(i.url and i.url.startswith("https://www.lidl.bg/p/") for i in items)
    assert all(i.image_url and i.image_url.startswith("https://") for i in items)
    assert all(i.valid_from and i.valid_to and i.valid_from <= i.valid_to for i in items)
    assert all(i.raw_category for i in items)
    assert sum(1 for i in items if i.old_price) >= 12


def test_known_item_with_old_price_and_dates() -> None:
    items = {i.external_id: i for i in parse_campaign(_read("promo_lidl_aktsiya.html"))}
    cream = items["10064896-20261019"]
    assert cream.title == "MILBONA Крем за мазане"
    assert cream.brand == "MILBONA"
    assert (cream.price, cream.old_price) == (0.99, 1.53)
    assert cream.unit == "150 g/опаковка"
    assert cream.valid_from == date(2026, 10, 19) and cream.valid_to == date(2026, 10, 25)
    assert cream.raw_category == "Сирена, млечни продукти и яйца / Сирене и кашкавал"
    assert cream.loyalty is None
    assert cream.url == "https://www.lidl.bg/p/milbona-krem-za-mazane/p10064896"

    # A plain weekly price: no old price, unit per kg.
    knuckle = items["10064895-20261019"]
    assert knuckle.title == "ПОРЦИЯ СВЕЖЕСТ Свински джолан"
    assert (knuckle.price, knuckle.old_price) == (2.99, None)
    assert knuckle.unit == "за kg"
    assert knuckle.description and "Акция" not in knuckle.description


def test_second_item_discount_keeps_its_condition() -> None:
    items = {i.external_id: i for i in parse_campaign(_read("promo_lidl_aktsiya.html"))}
    choc = items["10065469-20261022"]  # Thursday offer: starts 22.10.
    assert (choc.price, choc.old_price) == (0.81, 2.04)
    assert choc.valid_from == date(2026, 10, 22)
    assert "-60% на всеки втори" in choc.description
    assert "цена за втория продукт" in choc.description


def test_lidl_plus_prices_are_flagged() -> None:
    items = parse_campaign(_read("promo_lidl_lidlplus.html"))
    assert len(items) == 31
    assert all(i.loyalty == "Lidl Plus" for i in items)
    assert all(i.price and i.old_price and i.old_price > i.price for i in items)
    apples = next(i for i in items if i.external_id == "10065491-20261019")
    assert apples.title == "Български червени ябълки"
    assert (apples.price, apples.old_price) == (0.79, 1.59)
    assert apples.raw_category == "Плодове и зеленчуци / Плодове"


def test_brochure_overview_and_flyer_api() -> None:
    brochures = parse_brochure_overview(_read("promo_lidl_brochures.html"), TODAY)
    assert [b.title for b in brochures] == [
        "Кошница с грижа",
        "Заслужава си: По-малко сол и захар",
        "Седмични предложения",
    ]
    assert len({b.external_id for b in brochures}) == 3
    weekly = brochures[2]
    assert weekly.external_id == "01a13562-2d0c-7c4a-9ab6-ad7c525c6935"
    assert weekly.url == "https://www.lidl.bg/l/bg/broshura/19-10-25-10-169a97/ar/0"
    assert (weekly.valid_from, weekly.valid_to) == (date(2026, 10, 19), date(2026, 10, 25))
    assert brochures[0].valid_from == date(2026, 9, 28)
    assert all(b.cover_url and "imgproxy.leaflets.schwarz" in b.cover_url for b in brochures)

    assert flyer_identifier(weekly.url) == ("19-10-25-10-169a97", "0")
    flyer = parse_schwarz_flyer(json.loads(_read("promo_lidl_flyer.json")))
    assert flyer and flyer["page_count"] == 73
    merged = merge_flyer(weekly, flyer)
    assert merged.pdf_url and merged.pdf_url.endswith(".pdf")
    assert merged.page_count == 73
    assert merged.valid_to == date(2026, 10, 25)


def test_ddmm_range_infers_years() -> None:
    assert ddmm_range("от 19.10. до 25.10.", TODAY) == (date(2026, 10, 19), date(2026, 10, 25))
    assert ddmm_range("от 28.12. до 03.01.", date(2026, 12, 20)) == (date(2026, 12, 28), date(2027, 1, 3))
    assert ddmm_range("от 28.12. до 03.01.", date(2027, 1, 2)) == (date(2026, 12, 28), date(2027, 1, 3))
    assert ddmm_range("19.10.2026 – 15.11.2026") == (date(2026, 10, 19), date(2026, 11, 15))
    assert ddmm_range("По-малко сол и захар") == (None, None)


class _FakeFetch:
    """Serves fixtures by URL; records what the adapter asked for."""

    def __init__(self, pages: dict[str, str]) -> None:
        self.pages = pages
        self.calls: list[str] = []

    async def __call__(self, url: str, **kw) -> FetchResult:
        self.calls.append(url)
        body = self.pages.get(url)
        if body is None:
            return FetchResult(url, 404, "", FetchTier.HTTP)
        return FetchResult(url, 200, body, FetchTier.HTTP)


async def test_promotions_crawls_campaigns_and_dedupes() -> None:
    adapter = LidlPromoAdapter()
    fake = _FakeFetch(
        {
            "https://www.lidl.bg/": _read("promo_lidl_home.html"),
            "https://www.lidl.bg/c/aktsiya/a10104729": _read("promo_lidl_aktsiya.html"),
            "https://www.lidl.bg/c/lidl-plus-promotsii/a10039565": _read("promo_lidl_lidlplus.html"),
        }
    )
    adapter.fetch = fake  # type: ignore[method-assign]
    items = [i async for i in adapter.promotions()]
    assert len(fake.calls) == 19  # home + 18 campaigns (16 of them 404 here)
    ids = [i.external_id for i in items]
    assert len(ids) == len(set(ids))
    # The Акция page repeats 6 Lidl Plus products; they are yielded once.
    assert len(items) == 31 + 31 - 6
    assert not adapter.degraded


async def test_promotions_marks_degraded_when_pages_have_no_tiles() -> None:
    adapter = LidlPromoAdapter()
    adapter.fetch = _FakeFetch(  # type: ignore[method-assign]
        {
            "https://www.lidl.bg/": _read("promo_lidl_home.html"),
            "https://www.lidl.bg/c/aktsiya/a10104729": "<html><body>redesigned</body></html>",
        }
    )
    assert [i async for i in adapter.promotions()] == []
    assert adapter.degraded


async def test_brochures_use_the_flyer_api() -> None:
    adapter = LidlPromoAdapter()
    fake = _FakeFetch(
        {
            "https://www.lidl.bg/c/broshura/s10020060": _read("promo_lidl_brochures.html"),
            schwarz_flyer_url("19-10-25-10-169a97", "0"): _read("promo_lidl_flyer.json"),
        }
    )
    adapter.fetch = fake  # type: ignore[method-assign]
    brochures = [b async for b in adapter.brochures()]
    assert len(brochures) == 3 and len(fake.calls) == 4
    weekly = next(b for b in brochures if b.title == "Седмични предложения")
    assert weekly.page_count == 73 and weekly.pdf_url
    # API misses leave the listing data intact.
    basket = next(b for b in brochures if b.title == "Кошница с грижа")
    assert basket.pdf_url is None and basket.valid_to is not None
