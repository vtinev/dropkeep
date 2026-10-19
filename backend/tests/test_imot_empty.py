"""An empty imot.bg category is the end of results, not a broken adapter."""

from types import SimpleNamespace

from pricewatch.adapters.imot import ImotBgAdapter
from pricewatch.core.schemas import Filters

EMPTY = "<html><body><div class='results'></div></body></html>"


async def _crawl(adapter, filters):
    async def fetch(url, **kwargs):
        return SimpleNamespace(ok=True, blocked=False, text=EMPTY)

    adapter._fetch = fetch
    return [item async for item in adapter.crawl(None, filters)]


async def test_some_empty_categories_do_not_degrade(monkeypatch) -> None:
    adapter = ImotBgAdapter()
    adapter.degraded = False
    monkeypatch.setattr(adapter, "_segments_for_crawl", lambda filters: ["vila"])
    assert await _crawl(adapter, Filters(city="Бургас", max_pages=2)) == []
    assert adapter.degraded is False


async def test_every_category_empty_is_degraded(monkeypatch) -> None:
    adapter = ImotBgAdapter()
    adapter.degraded = False
    monkeypatch.setattr(adapter, "_segments_for_crawl", lambda filters: ["vila", "hotel", None])
    assert await _crawl(adapter, Filters(city="Бургас", max_pages=2)) == []
    assert adapter.degraded is True
