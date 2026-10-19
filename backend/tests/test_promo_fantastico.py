"""Fantastico chain adapter over the captured КЗП price file and brochure page."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from pricewatch.adapters.promo_fantastico import (
    FantasticoPromoAdapter,
    kzp_url,
    parse_brochures,
    parse_kzp_csv,
)
from pricewatch.core.enums import FetchTier
from pricewatch.scraping.fetcher import FetchResult

FIX = Path(__file__).parents[1] / "pricewatch/adapters/fixtures"
KZP = (FIX / "promo_fantastico_kzp.csv").read_text(encoding="utf-8")
OFFERS = (FIX / "promo_fantastico_offers.html").read_text(encoding="utf-8")


def test_kzp_promotions_fold_stores() -> None:
    items = parse_kzp_csv(KZP)
    assert len(items) >= 100
    assert len({i.external_id for i in items}) == len(items)
    assert all(i.chain == "fantastico" and i.currency == "EUR" and i.price for i in items)
    assert all(i.old_price is None or i.old_price > i.price for i in items)
    # The fixture holds two stores; shared products are folded into one offer.
    assert max(i.raw["stores"] for i in items) == 2


def test_known_kzp_offer() -> None:
    item = next(i for i in parse_kzp_csv(KZP) if i.raw["code"] == "001841")
    assert item.title == "МАСЛО КРАВЕ DEUTSCHE MARKENBUTTER 250 ГР КРАВАРКА"
    assert item.price == 2.19 and item.old_price == 3.78
    assert item.external_id == "001841-2.19"


def test_non_kzp_text_yields_nothing() -> None:
    assert parse_kzp_csv("<html>error</html>") == []


def test_brochures() -> None:
    items = parse_brochures(OFFERS)
    # 902299630 is the "Легенда цени" price-legend page, which is not a brochure.
    assert [b.external_id for b in items] == ["640385478", "570981755"]
    weekly = items[0]
    assert weekly.title == "Фантастико брошура 15.10 – 21.10.2026"
    assert weekly.url == "https://online.flippingbook.com/view/640385478/"
    assert (weekly.valid_from, weekly.valid_to) == (date(2026, 10, 15), date(2026, 10, 21))
    assert weekly.cover_url and weekly.cover_url.startswith(
        "https://www.fantastico.bg/attachments/"
    )


async def test_adapter_wiring() -> None:
    adapter = FantasticoPromoAdapter()
    calls: list[str] = []

    async def fetch(url: str, **_kw) -> FetchResult:
        calls.append(url)
        body = KZP if "kzp" in url else OFFERS
        return FetchResult(url=url, status=200, text=body, tier=FetchTier.HTTP)

    adapter.fetch = fetch  # type: ignore[method-assign]
    assert len([i async for i in adapter.promotions()]) >= 100
    assert len([b async for b in adapter.brochures()]) == 2
    assert calls[0] == kzp_url() and len(calls) == 2
    assert not adapter.degraded
