"""Tests for the IKEA Bulgaria full-catalog adapter."""

from __future__ import annotations

from dropkeep.adapters.base import Filters, get_adapter
from dropkeep.adapters.ikea import IkeaAdapter
from dropkeep.core.enums import FetchTier
from dropkeep.scraping.fetcher import FetchResult

_SEARCH_HTML = """<!doctype html>
<html><body>
  <div class="at-product-tile" data-product="49428232"
       data-product-data='[{"productCategory":"Релси за пердета"}]'>
    <a class="at-product-tile__url"
       href="https://www.ikea.bg:443/products/vidga-edinichen-korniz/49428232">
      <img data-src="https://www.ikea.bg/images/vidga.jpg" alt="VIDGA" />
    </a>
    <span class="price-module__name-decorator">VIDGA</span>
    <span class="price-module__description">единичен корниз, 140 см</span>
    <div class="price-module">
      <span class="price-module__current-price"
            data-price-container='{"Price":15.35}'>1535 €</span>
    </div>
  </div>
</body></html>
"""


def test_ikea_adapter_is_registered():
    adapter = get_adapter("ikea")
    assert isinstance(adapter, IkeaAdapter)
    assert adapter.spec.base_url == "https://www.ikea.bg"
    assert adapter.spec.country == "BG"


def test_ikea_search_url_builds_query_and_pagination():
    adapter = IkeaAdapter()
    assert adapter._search_url("VIDGA", 1) == "https://www.ikea.bg/search-results/?query=VIDGA"
    assert adapter._search_url("VIDGA", 2) == "https://www.ikea.bg/search-results/?query=VIDGA&pg=2"


async def test_ikea_search_parses_tiles_and_exact_eur_price(monkeypatch):
    adapter = IkeaAdapter()

    async def fake_fetch(url: str, ttl: int | None = None) -> FetchResult:
        return FetchResult(url=url, status=200, text=_SEARCH_HTML, tier=FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fake_fetch)

    items = [item async for item in adapter.search("VIDGA", Filters(max_pages=1))]
    assert len(items) == 1
    assert items[0].external_id == "49428232"
    assert items[0].title == "VIDGA единичен корниз, 140 см"
    assert items[0].url == "https://www.ikea.bg/products/vidga-edinichen-korniz/49428232"
    assert items[0].price == 15.35
    assert items[0].currency == "EUR"
    assert items[0].brand == "IKEA"
    assert items[0].category == "Релси за пердета"


async def test_ikea_fetch_item_parses_product_page(monkeypatch):
    detail_html = """<!doctype html>
    <html><head>
      <meta property="og:image" content="https://www.ikea.bg/images/vidga.jpg" />
    </head><body>
      <h1>VIDGA единичен корниз</h1>
      <span class="price-module__current-price"
            data-price-container='{"Price":15.35}'>1535 €</span>
    </body></html>
    """
    adapter = IkeaAdapter()

    async def fake_fetch(url: str, ttl: int | None = None) -> FetchResult:
        return FetchResult(url=url, status=200, text=detail_html, tier=FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fake_fetch)

    item = await adapter.fetch_item("https://www.ikea.bg/products/vidga-edinichen-korniz/49428232")
    assert item is not None
    assert item.external_id == "49428232"
    assert item.title == "VIDGA единичен корниз"
    assert item.price == 15.35
    assert item.image_url == "https://www.ikea.bg/images/vidga.jpg"
