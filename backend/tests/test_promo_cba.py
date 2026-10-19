"""CBA chain adapter over the captured cba.bg brochure page."""

from __future__ import annotations

from pathlib import Path

from pricewatch.adapters.promo_cba import CbaPromoAdapter, parse_brochures
from pricewatch.core.enums import FetchTier
from pricewatch.scraping.fetcher import FetchResult

FIX = Path(__file__).parents[1] / "pricewatch/adapters/fixtures"
HTML = (FIX / "promo_cba_brochures.html").read_text(encoding="utf-8")


def test_regional_brochures() -> None:
    items = parse_brochures(HTML)
    assert [b.external_id for b in items] == ["51", "50", "49"]
    sofia = items[0]
    assert sofia.title == "Седмична брошура – София"
    assert sofia.url == "https://cba.bg/brochures_view.php?id=51"
    assert sofia.pdf_url == "https://cba.bg/images/brochures/weekly/sofia/kome.pdf"
    assert sofia.cover_url == "https://cba.bg/images/brochures/weekly/sofia/kome.jpg"
    assert all(b.pdf_url and b.pdf_url.endswith(".pdf") for b in items)


async def test_adapter_has_no_promotions_and_flags_drift() -> None:
    adapter = CbaPromoAdapter()

    async def fetch(url: str, **_kw) -> FetchResult:
        return FetchResult(
            url=url, status=200, text="<html><body>new layout</body></html>", tier=FetchTier.HTTP
        )

    adapter.fetch = fetch  # type: ignore[method-assign]
    assert [i async for i in adapter.promotions()] == []
    assert [b async for b in adapter.brochures()] == []
    assert adapter.degraded
