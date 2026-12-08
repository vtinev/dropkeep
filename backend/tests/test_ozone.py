"""Ozone search through the storefront's public Algolia index."""

from __future__ import annotations

import json

import pytest

from dropkeep.adapters.retailers import OzoneAdapter, ozone_item, ozone_search_config
from dropkeep.core.enums import FetchTier
from dropkeep.core.schemas import Filters
from dropkeep.scraping.fetcher import FetchResult

PAGE = (
    '<html><script>var algoliaConfig = {"extensionVersion":"1.19.0",'
    '"applicationId":"APP123","indexName":"ozoneBg_default","instant":{'
    '"infiniteScrollEnabled":false,"apiKey":"SEARCHKEY"},'
    '"autocomplete":{"enabled":true,"apiKey":"OTHERKEY"}};</script></html>'
)
HIT = {
    "name": "Конструктор LEGO Iconic - Голяма мини фигура на Дядо Коледа (40820)",
    "url": "https://www.ozone.bg/product/konstruktor-lego-iconic-40820/",
    "sku": "TYTY0078818N",
    "image_url": "//www.ozone.bg/media/catalog/product/santa-20.jpg",
    "price": {"EUR": {"default": 47.39, "default_original_formated": "62,99 €"}},
    "oz_common_brand": "LEGO",
    "oz_out_of_stock": 0,
}


def test_search_config_uses_the_instant_search_key() -> None:
    assert ozone_search_config(PAGE) == ("APP123", "ozoneBg_default_products", "SEARCHKEY")
    assert ozone_search_config("<html>no config</html>") is None


def test_hit_becomes_an_item() -> None:
    item = ozone_item(HIT)
    assert item is not None
    assert (item.external_id, item.price, item.currency, item.brand) == (
        "TYTY0078818N",
        47.39,
        "EUR",
        "LEGO",
    )
    assert item.image_url == "https://www.ozone.bg/media/catalog/product/santa-20.jpg"
    assert item.in_stock
    assert ozone_item({**HIT, "oz_out_of_stock": 1}).in_stock is False
    assert ozone_item({"url": "https://www.ozone.bg/x/"}) is None


async def test_search_reads_the_page_then_queries_the_index(monkeypatch) -> None:
    adapter = OzoneAdapter()
    calls: list[dict] = []

    async def fetch(url, **kw):
        calls.append({"url": url, **kw})
        if "algolia" in url:
            return FetchResult(
                url, 200, json.dumps({"hits": [HIT, HIT | {"sku": "B"}]}), FetchTier.FEED
            )
        return FetchResult(url, 200, PAGE, FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fetch)
    items = [i async for i in adapter.search("lego", Filters(limit=1))]
    assert [i.external_id for i in items] == ["TYTY0078818N"]
    query = calls[1]
    assert query["url"] == "https://APP123-dsn.algolia.net/1/indexes/ozoneBg_default_products/query"
    assert query["method"] == "POST"
    assert query["json_body"]["query"] == "lego"
    assert query["headers"]["X-Algolia-API-Key"] == "SEARCHKEY"
    assert not adapter.degraded


async def test_page_without_search_config_is_degraded(monkeypatch) -> None:
    adapter = OzoneAdapter()

    async def fetch(url, **_kw):
        return FetchResult(url, 200, "<html>changed</html>", FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fetch)
    assert [i async for i in adapter.search("lego", Filters(limit=5))] == []
    assert adapter.degraded


async def test_failed_search_page_is_an_error(monkeypatch) -> None:
    adapter = OzoneAdapter()

    async def fetch(url, **_kw):
        return FetchResult(url, 403, "denied", FetchTier.HTTP, blocked=True)

    monkeypatch.setattr(adapter, "fetch", fetch)
    with pytest.raises(RuntimeError, match="ozone: blocked"):
        [i async for i in adapter.search("lego", Filters(limit=5))]
