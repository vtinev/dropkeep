"""T MARKET chain adapter over the captured КЗП export and brochuresdata.json."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from pricewatch.adapters.promo_tmarket import (
    KZP_URL,
    TMarketPromoAdapter,
    brochures_url,
    parse_brochures,
    parse_kzp_csv,
)
from pricewatch.core.enums import FetchTier
from pricewatch.scraping.fetcher import FetchResult

FIX = Path(__file__).parents[1] / "pricewatch/adapters/fixtures"
KZP = (FIX / "promo_tmarket_kzp.csv").read_text(encoding="utf-8")
BROCHURES = (FIX / "promo_tmarket_brochures.json").read_text(encoding="utf-8")


def test_kzp_promotions() -> None:
    items = parse_kzp_csv(KZP)
    assert len(items) >= 60
    assert len({i.external_id for i in items}) == len(items)
    assert all(i.chain == "tmarket" and i.currency == "EUR" and i.price for i in items)
    assert all(i.valid_from and i.valid_to for i in items)
    assert sum(1 for i in items if i.loyalty == "Карта Благодаря") >= 20


def test_known_kzp_offers() -> None:
    items = {i.raw["code"]: i for i in parse_kzp_csv(KZP)}
    milk = items["492363"]
    assert milk.title == "Прясно мляко MY DAY 3,5% 1л"
    assert milk.price == 1.49 and milk.old_price == 1.76
    assert milk.loyalty == "Карта Благодаря"
    assert (milk.valid_from, milk.valid_to) == (date(2026, 9, 29), date(2026, 10, 19))
    assert milk.external_id == "492363-2026-09-29"
    one_plus_one = [i for i in items.values() if i.description == "1+1"]
    assert one_plus_one and all(i.loyalty is None for i in one_plus_one)


def test_brochures_name_editions() -> None:
    # Ended brochures come through too; the promotions service retires them.
    items = [b for b in parse_brochures(BROCHURES) if b.valid_to and b.valid_to >= date(2026, 10, 19)]
    assert len(items) == 10
    assert len({b.external_id for b in items}) == len(items)
    weekly = next(b for b in items if b.url.endswith("/430962467/"))
    assert weekly.title == "Седмична брошура (54 магазина)"
    assert (weekly.valid_from, weekly.valid_to) == (date(2026, 10, 20), date(2026, 10, 26))
    assert weekly.cover_url == (
        "https://cdncloudcart.com/17690/files/image/43-nacionalna.png?1792045237"
    )
    assert any(b.title == "Брошура Карта Благодаря (54 магазина)" for b in items)
    assert parse_brochures("<html>") == []


def test_brochures_url_busts_cdn_hourly() -> None:
    assert brochures_url(7200.0) == brochures_url(10799.0) != brochures_url(10800.0)


async def test_adapter_wiring() -> None:
    adapter = TMarketPromoAdapter()
    calls: list[str] = []

    async def fetch(url: str, **_kw) -> FetchResult:
        calls.append(url)
        body = KZP if url == KZP_URL else BROCHURES
        return FetchResult(url=url, status=200, text=body, tier=FetchTier.HTTP)

    adapter.fetch = fetch  # type: ignore[method-assign]
    assert len([i async for i in adapter.promotions()]) >= 60
    [b async for b in adapter.brochures()]  # date-filtered against today: count varies
    assert len(calls) == 2
    assert not adapter.degraded
