"""Tests for the Praktiker.bg full-catalog adapter."""

from __future__ import annotations

import json

from dropkeep.adapters.base import Filters, get_adapter
from dropkeep.adapters.praktiker import PraktikerAdapter
from dropkeep.core.enums import FetchTier
from dropkeep.scraping.fetcher import FetchResult


def _ng_state_html(payload: dict) -> str:
    return (
        "<!doctype html><html><body>"
        f'<script id="ng-state" type="application/json">{json.dumps(payload)}</script>'
        "</body></html>"
    )


def test_praktiker_adapter_is_registered():
    adapter = get_adapter("praktiker")
    assert isinstance(adapter, PraktikerAdapter)
    assert adapter.spec.base_url == "https://praktiker.bg"
    assert adapter.spec.country == "BG"


def test_praktiker_search_url_uses_path_segment():
    adapter = PraktikerAdapter()
    assert adapter._search_url("СВТ 4x1.5", 0) == (
        "https://praktiker.bg/bg/search/%D0%A1%D0%92%D0%A2%204x1.5"
    )
    assert adapter._search_url("СВТ 4x1.5", 1).endswith("?currentPage=1")


async def test_praktiker_search_parses_ng_state_products(monkeypatch):
    html = _ng_state_html(
        {
            "cx-state": {
                "product": {
                    "search": {
                        "results": {
                            "products": [
                                {
                                    "code": "451353",
                                    "name": "КАБЕЛ СВТ CBC 4x1.5",
                                    "url": "/bg/Kabeli/KABEL-SVT-CBC/p/451353",
                                    "price": {"value": 1.17, "currencyIso": "EUR"},
                                    "stock": {"stockLevelStatus": "inStock"},
                                    "purchasable": True,
                                }
                            ]
                        }
                    }
                }
            }
        }
    )

    adapter = PraktikerAdapter()

    async def fake_fetch(url: str, ttl: int | None = None) -> FetchResult:
        return FetchResult(url=url, status=200, text=html, tier=FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fake_fetch)

    items = [item async for item in adapter.search("СВТ 4x1.5", Filters(max_pages=1))]
    assert len(items) == 1
    assert items[0].external_id == "451353"
    assert items[0].url == "https://praktiker.bg/bg/Kabeli/KABEL-SVT-CBC/p/451353"
    assert items[0].price == 1.17
    assert items[0].currency == "EUR"
    assert items[0].in_stock is True


async def test_praktiker_fetch_item_parses_product_detail(monkeypatch):
    html = _ng_state_html(
        {
            "cx-state": {
                "product": {
                    "details": {
                        "entities": {
                            "451351": {
                                "details": {
                                    "value": {
                                        "code": "451351",
                                        "name": "КАБЕЛ СВТ CBC 3x1.5",
                                        "url": "/bg/Kabeli/KABEL-SVT-CBC/p/451351",
                                        "price": {"value": 1.75, "currencyIso": "EUR"},
                                        "stock": {"stockLevelStatus": "inStock"},
                                        "purchasable": True,
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    )

    adapter = PraktikerAdapter()

    async def fake_fetch(url: str, ttl: int | None = None) -> FetchResult:
        return FetchResult(url=url, status=200, text=html, tier=FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fake_fetch)

    item = await adapter.fetch_item("https://praktiker.bg/bg/Kabeli/KABEL-SVT-CBC/p/451351")
    assert item is not None
    assert item.external_id == "451351"
    assert item.price == 1.75
    assert item.url == "https://praktiker.bg/bg/Kabeli/KABEL-SVT-CBC/p/451351"
