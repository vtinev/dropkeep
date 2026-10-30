from pathlib import Path

from pricewatch.adapters.pazaruvaj import PazaruvajAdapter
from pricewatch.core.enums import FetchTier
from pricewatch.core.schemas import Filters
from pricewatch.scraping.fetcher import FetchResult


async def test_search_keeps_multi_offer_monitor_and_single_shop_variant(monkeypatch):
    """Replay the response that skipped the exact model but kept 272URXDE."""
    markup = (
        Path(__file__).parents[1] / "pricewatch/adapters/fixtures/pazaruvaj_search.html"
    ).read_text()
    adapter = PazaruvajAdapter()

    async def fetch(url, **kwargs):
        assert url.endswith("st=MSI+MPG+272URX")
        return FetchResult(url, 200, markup, FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fetch)
    items = [item async for item in adapter.search("MSI MPG 272URX", Filters())]
    assert [item.external_id for item in items] == ["1178123332", "1216989427"]
    assert items[0].title == "MSI MPG 272URX Монитори"
    assert items[0].url.endswith("/msi/mpg-272urx-p1178123332")
    assert items[0].price == 836.91 and items[0].currency == "EUR"
    assert items[0].seller == "2 оферти"
    assert all("Jump.php" not in item.url for item in items)
    assert not adapter.degraded
