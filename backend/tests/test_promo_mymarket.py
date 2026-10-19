"""My Market adapter: saved live brochures / viewer / specials pages (no network)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from pricewatch.adapters.promo_mymarket import (
    MyMarketAdapter,
    parse_brochures,
    parse_pdf_url,
    parse_specials,
)
from pricewatch.scraping.fetcher import FetchResult, FetchTier

FIXTURES = Path(__file__).parents[1] / "pricewatch/adapters/fixtures"


def _html(name: str) -> str:
    return (FIXTURES / f"promo_mymarket_{name}.html").read_text(encoding="utf-8")


def test_brochures_page() -> None:
    items = parse_brochures(_html("brochures"))
    assert [i.external_id for i in items] == ["645", "644"]
    main = items[1]
    assert main.chain == "mymarket"
    assert main.title == "Брошура Май Маркет"
    assert main.url == "https://www.my-market.bg/brochure.php?libID=644"
    assert (main.valid_from, main.valid_to) == (date(2026, 10, 8), date(2026, 10, 21))
    assert main.cover_url and main.cover_url.startswith("https://www.my-market.bg/images/22765_")
    assert " " not in main.cover_url
    assert (items[0].valid_from, items[0].valid_to) == (date(2026, 10, 8), date(2026, 11, 4))


def test_viewer_pdf_url() -> None:
    assert parse_pdf_url(_html("viewer")) == (
        "https://www.my-market.bg/pdfs/22766_Broshura_08.10-21.10.2026.pdf"
    )
    assert parse_pdf_url("<html></html>") is None


def test_specials_products() -> None:
    items = parse_specials(_html("specials"))
    assert len(items) == 11  # the unnamed "period" banner tile is skipped
    assert len({i.external_id for i in items}) == len(items)
    assert all(i.chain == "mymarket" and i.price is None for i in items)
    cheese = next(i for i in items if i.external_id == "22762")
    assert cheese.title == "Кашкавал крави Родопчанка"
    assert cheese.unit == "1 кг"
    assert cheese.image_url and cheese.image_url.endswith("22762_00.%20kashkaval%20kravi%20rodopchanka%20TOP.png")


async def test_brochures_fetch_pdf_per_viewer(monkeypatch) -> None:
    adapter = MyMarketAdapter()

    async def fake_fetch(url: str, **kw) -> FetchResult:
        text = _html("brochures") if url.endswith("brochures.php") else _html("viewer")
        return FetchResult(url=url, status=200, text=text, tier=FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fake_fetch)
    items = [b async for b in adapter.brochures()]
    assert len(items) == 2 and all(b.pdf_url for b in items)
