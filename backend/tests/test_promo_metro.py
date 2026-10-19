"""METRO chain adapter over JSON captured from shop.metro.bg and the catalogue API."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from pricewatch.adapters.promo_metro import (
    BATCH,
    MetroPromoAdapter,
    parse_catalogs,
    parse_search,
    parse_variants,
    variants_url,
)
from pricewatch.core.enums import FetchTier
from pricewatch.scraping.fetcher import FetchResult

FIX = Path(__file__).parents[1] / "pricewatch/adapters/fixtures"
SEARCH = (FIX / "promo_metro_search.json").read_text(encoding="utf-8")
VARIANTS = (FIX / "promo_metro_variants.json").read_text(encoding="utf-8")
CATALOGS = (FIX / "promo_metro_catalogs.json").read_text(encoding="utf-8")


def test_search_page() -> None:
    ids, pages = parse_search(SEARCH)
    assert len(ids) == 100 and pages == 4
    assert all(i.startswith("BTY-") for i in ids)
    assert parse_search("not json") == ([], 0)


def test_variants_keep_only_promoted_bundles() -> None:
    items = parse_variants(VARIANTS)
    assert len(items) == 13  # lemons and a voucher-only 6-pack are skipped
    assert len({i.external_id for i in items}) == len(items)
    assert all(i.chain == "metro" and i.currency == "EUR" and i.price for i in items)
    assert all(i.valid_from and i.valid_to and i.valid_from <= i.valid_to for i in items)
    assert all(i.raw_category and i.image_url for i in items)
    assert not any(i.title == "ЛИМОНИ" for i in items)


def test_known_article_fields() -> None:
    item = next(i for i in parse_variants(VARIANTS) if i.title.startswith("Glenfiddich"))
    assert item.external_id == "BTY-X14961300320021-1047041"
    assert item.price == 41.99 and item.old_price == 64.94  # VAT-inclusive prices
    assert item.brand == "Glenfiddich"
    # 2026-10-07T21:00Z .. 2026-11-04T21:59Z are Sofia dates 08.10 .. 04.11.
    assert (item.valid_from, item.valid_to) == (date(2026, 10, 8), date(2026, 11, 4))
    assert item.raw_category == "Хранителни стоки / Напитки / Високоалкохолни напитки / Уиски"
    assert item.description == "5% ОТСТЪПКА УИСКИ КАТАЛОГ: от 3 бр. 39.89 €"
    assert item.url == "https://shop.metro.bg/shop/pv/BTY-X149613/0032/0021"


def test_category_prefers_merchandise_tree_and_multi_bundle() -> None:
    items = parse_variants(VARIANTS)
    roll = next(i for i in items if i.title.startswith("Fine Life Кухненска"))
    assert roll.raw_category.startswith("Нехранителни стоки / Нашите Марки")  # only trees it has
    paper = [i for i in items if i.title.startswith("SIGMA Копирна хартия")]
    assert {i.unit for i in paper} == {None, "5 бр."}
    assert all(i.old_price is None for i in paper)  # promoted without a strike price


def test_catalogues() -> None:
    items = parse_catalogs(CATALOGS, date(2026, 10, 19))
    assert len(items) == 18
    assert len({b.external_id for b in items}) == len(items)
    food = next(b for b in items if b.external_id == "3433874")
    assert food.title == "Хранителни стоки"
    assert food.url == "https://catalogues.metro.bg/food-2622/page/1"
    assert food.cover_url and "cover_page.jpg" in food.cover_url
    assert (food.valid_from, food.valid_to) == (date(2026, 10, 22), date(2026, 11, 4))
    # Catalogues that ended before "today" are dropped.
    assert len(parse_catalogs(CATALOGS, date(2026, 10, 25))) < len(items)


def test_variants_url_batches() -> None:
    url = variants_url(["BTY-A", "BTY-B"])
    assert "ids=BTY-A&ids=BTY-B" in url and "storeIds=00010" in url
    assert BATCH <= 40


async def test_adapter_wiring() -> None:
    adapter = MetroPromoAdapter()
    calls: list[str] = []

    async def fetch(url: str, **_kw) -> FetchResult:
        calls.append(url)
        if "articlesearch" in url:
            body = SEARCH if "page=1&" in url else '{"resultIds": [], "totalPages": 4}'
        elif "betty-variants" in url:
            body = VARIANTS
        elif "catalog-filter" in url:
            body = CATALOGS
        else:
            body = ""
        return FetchResult(url=url, status=200 if body else 404, text=body, tier=FetchTier.HTTP)

    adapter.fetch = fetch  # type: ignore[method-assign]
    promos = [i async for i in adapter.promotions()]
    assert len(promos) == 13  # the same fixture answers every batch; deduped
    assert sum("articlesearch" in c for c in calls) == 4
    assert sum("betty-variants" in c for c in calls) == 3  # 100 ids / 40
    brochures = [b async for b in adapter.brochures()]
    assert brochures and all(b.chain == "metro" for b in brochures)
    assert not adapter.degraded
