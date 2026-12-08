import pytest

from dropkeep.adapters.pazaruvaj import PazaruvajAdapter
from dropkeep.core.enums import FetchTier
from dropkeep.core.schemas import Filters
from dropkeep.scraping.fetcher import FetchResult
from tests.conftest import FIXTURES


async def test_search_keeps_multi_offer_monitor_and_single_shop_variant(monkeypatch):
    """Replay the response that skipped the exact model but kept 272URXDE."""
    markup = (FIXTURES / "pazaruvaj_search.html").read_text()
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


async def test_search_reports_an_anti_bot_block_instead_of_no_results(monkeypatch):
    """A Cloudflare challenge used to look like a clean, empty search."""
    adapter = PazaruvajAdapter()

    async def fetch(url, **kwargs):
        return FetchResult(url, 403, "Checking security", FetchTier.HTTP, blocked=True)

    monkeypatch.setattr(adapter, "fetch", fetch)
    with pytest.raises(RuntimeError, match="blocked by the site's anti-bot check"):
        [item async for item in adapter.search("SSD 1TB", Filters())]


async def test_search_reports_a_failed_fetch_instead_of_no_results(monkeypatch):
    """A fetch tier that cannot run (no browser service) used to show a green, empty search."""
    adapter = PazaruvajAdapter()

    async def fetch(url, **kwargs):
        return FetchResult(url, 0, "", FetchTier.BROWSER, error="all tiers unavailable")

    monkeypatch.setattr(adapter, "fetch", fetch)
    with pytest.raises(RuntimeError, match=r"search failed .*all tiers unavailable"):
        [item async for item in adapter.search("RTX 4070 Super", Filters())]


async def test_fetch_uses_the_safari_browser_profile(monkeypatch):
    """Cloudflare challenges the Chrome and Firefox profiles on Pazaruvaj but serves Safari."""
    adapter = PazaruvajAdapter()
    seen = {}

    async def fetch(url, **kwargs):
        seen.update(kwargs)
        return FetchResult(url, 200, "<html></html>", FetchTier.HTTP)

    monkeypatch.setattr(adapter.fetcher, "fetch", fetch)
    await adapter.fetch("https://www.pazaruvaj.com/CategorySearch.php?st=ssd")
    assert seen["impersonate"] == "safari"
