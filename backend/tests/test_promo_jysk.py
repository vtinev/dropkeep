"""JYSK promo adapter: parsing of real captured /api/search and /campaign pages."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from pricewatch.adapters.promo_jysk import (
    JyskPromoAdapter,
    parse_brochures,
    parse_offers,
    search_url,
)
from pricewatch.core.enums import FetchTier
from pricewatch.scraping.fetcher import FetchResult

FIX = Path(__file__).parents[1] / "pricewatch/adapters/fixtures"


def _offers() -> dict:
    return json.loads((FIX / "promo_jysk_offers.json").read_text(encoding="utf-8"))


def _campaign() -> str:
    return (FIX / "promo_jysk_campaign.html").read_text(encoding="utf-8")


def test_parse_offers_reads_every_product() -> None:
    items = parse_offers(_offers())
    assert len(items) == 20
    assert len({i.external_id for i in items}) == len(items)
    assert all(i.chain == "jysk" and i.currency == "EUR" for i in items)
    assert all(i.price and i.old_price and i.old_price > i.price for i in items)
    assert all(i.url and i.url.startswith("https://jysk.bg/") for i in items)
    assert all(i.image_url and ".jysk.com/getimage/" in i.image_url for i in items)
    assert all(i.raw_category for i in items)
    assert all(i.valid_to == date(2026, 10, 26) for i in items)


def test_known_offer_fields() -> None:
    item = next(i for i in parse_offers(_offers()) if i.raw["article"] == "4128650")
    assert item.title == "Завивка шерпа 135x200 BAGN топлеща бежова"
    assert item.price == 13.5 and item.old_price == 34.99
    assert item.unit == "бр."
    assert item.brand == "JYSK"
    assert item.raw_category == "Спалня"
    assert item.valid_from == date(2026, 9, 27)
    assert item.external_id == "4128650-20261026"
    assert item.discount_pct is None  # old price is known, so no stated percentage


def test_search_url_sends_json_filters_and_facets() -> None:
    query = parse_qs(urlparse(search_url(3)).query)
    assert json.loads(query["filters"][0]) == {"field_offer": True}
    assert query["facets"] == ["field_offer"]
    assert query["page"] == ["3"]


def test_parse_brochures_reads_ipaper_list() -> None:
    papers = parse_brochures(_campaign())
    assert len(papers) == 1
    paper = papers[0]
    assert paper.title == "Оферти на седмицата"
    assert paper.external_id == "ce0c7828_5372_41fe_9d89_68bf9dc8a8b6"
    assert paper.url.startswith("https://ipaper.ipapercms.dk/jysk/bg/CampaignPaper/")
    assert paper.cover_url and "Image.ashx" in paper.cover_url


@pytest.mark.asyncio
async def test_promotions_paginates_until_last_page(monkeypatch) -> None:
    adapter = JyskPromoAdapter()
    payload = _offers()
    calls: list[str] = []

    async def fake_fetch(url: str, **kw) -> FetchResult:
        calls.append(url)
        page = int(parse_qs(urlparse(url).query)["page"][0])
        body = dict(payload, totalPages=2) if page == 1 else dict(payload, data=[], totalPages=2)
        return FetchResult(url, 200, json.dumps(body), FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fake_fetch)
    items = [i async for i in adapter.promotions()]
    assert len(items) == 20
    assert len(calls) == 2
    assert not adapter.degraded


@pytest.mark.asyncio
async def test_brochures_flags_degraded_when_list_missing(monkeypatch) -> None:
    adapter = JyskPromoAdapter()

    async def fake_fetch(url: str, **kw) -> FetchResult:
        return FetchResult(url, 200, "<html><body>changed</body></html>", FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fake_fetch)
    assert [b async for b in adapter.brochures()] == []
    assert adapter.degraded
