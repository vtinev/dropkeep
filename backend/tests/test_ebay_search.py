"""eBay HTML search reports a failed fetch instead of returning no results."""

from __future__ import annotations

import pytest

from dropkeep.adapters.ebay import EbayAdapter
from dropkeep.core.enums import FetchTier
from dropkeep.core.schemas import Filters
from dropkeep.scraping.fetcher import FetchResult


async def test_failed_html_search_is_an_error_not_no_results(monkeypatch) -> None:
    adapter = EbayAdapter()

    async def no_token():
        return None

    async def fetch(url, **_kw):
        return FetchResult(url, 0, "", FetchTier.STEALTH_HTTP, error="all tiers unavailable")

    monkeypatch.setattr(adapter, "_get_token", no_token)
    monkeypatch.setattr(adapter, "fetch", fetch)
    with pytest.raises(RuntimeError, match=r"ebay: search failed .*all tiers unavailable"):
        [item async for item in adapter.search("rtx 4070", Filters(limit=5))]


async def test_blocked_html_search_says_so(monkeypatch) -> None:
    adapter = EbayAdapter()

    async def no_token():
        return None

    async def fetch(url, **_kw):
        return FetchResult(url, 403, "denied", FetchTier.HTTP, blocked=True)

    monkeypatch.setattr(adapter, "_get_token", no_token)
    monkeypatch.setattr(adapter, "fetch", fetch)
    with pytest.raises(
        RuntimeError, match=r"ebay: blocked by the site's anti-bot check \(HTTP 403"
    ):
        [item async for item in adapter.search("rtx 4070", Filters(limit=5))]
