"""Kimbino brochure aggregator: parsing saved live store pages (no network)."""

from __future__ import annotations

from datetime import date

from pricewatch.adapters.promo_kimbino import STORES, KimbinoAdapter, parse_store
from pricewatch.promos.chains import CHAINS
from pricewatch.scraping.fetcher import FetchResult, FetchTier
from tests.conftest import FIXTURES


def _html(name: str) -> str:
    return (FIXTURES / f"promo_kimbino_{name}.html").read_text(encoding="utf-8")


def test_kaufland_page_lists_all_brochures_with_dates_and_covers() -> None:
    items = parse_store(_html("kaufland"), "kaufland")
    assert items is not None and len(items) == 15
    assert len({i.external_id for i in items}) == len(items)
    assert all(i.chain == "kaufland" for i in items)
    assert all(i.valid_from and i.valid_to and i.valid_from <= i.valid_to for i in items)
    assert all(i.cover_url and i.cover_url.startswith("https://eu.kimbicdn.com/") for i in items)
    # Cyrillic store slug in the JSON-LD URL is percent-encoded.
    assert all(i.url.isascii() and i.url.startswith("https://www.kimbino.bg/") for i in items)


def test_known_brochure_fields() -> None:
    items = parse_store(_html("kaufland"), "kaufland")
    weekly = next(i for i in items if i.external_id == "6046497")
    assert weekly.title == "Кауфланд Cедмична брошура"
    assert (weekly.valid_from, weekly.valid_to) == (date(2026, 10, 19), date(2026, 10, 25))
    assert weekly.url.endswith("kaufland-cedmicna-brosura-ot-ponedelnik-19-10-2026-6046497/")
    # Its image is an @id reference to the page's #primaryimage node.
    assert weekly.cover_url and "/bg/data/2/" in weekly.cover_url


def test_pepco_single_brochure_resolves_primary_image_reference() -> None:
    (item,) = parse_store(_html("pepco"), "pepco")
    assert item.external_id == "6046368"
    assert item.title == "Pepco брошура"
    assert (item.valid_from, item.valid_to) == (date(2026, 10, 15), date(2026, 10, 21))
    assert item.cover_url and item.cover_url.endswith("/bg/data/73/46368/0.jpg?t=1792039100")


def test_store_without_brochures_is_empty_not_drift() -> None:
    assert parse_store(_html("mymarket"), "mymarket") == []
    assert parse_store("<html><body>changed layout</body></html>", "pepco") is None


def test_store_mapping_targets_catalogue_chains_only() -> None:
    assert set(STORES.values()) <= set(CHAINS)
    for wanted in (
        "dm",
        "lilly",
        "pepco",
        "aiko",
        "zora",
        "technopolis",
        "technomarket",
        "jysk",
        "fantastico",
        "tmarket",
        "cba",
        "burlex",
        "mymarket",
        "metro",
        "billa",
        "praktiker",
        "mrbricolage",
        "homemax",
    ):
        assert wanted in STORES.values()
    assert STORES["supermarket-burleks"] == "burlex"
    assert STORES["dm-drogeriemarkt"] == "dm"
    assert STORES["fantastiko"] == "fantastico"
    assert set(KimbinoAdapter.chains) == set(STORES.values())
    assert len(STORES) <= 40  # one request per store keeps a run polite


async def test_brochures_keeps_results_but_flags_failed_stores(monkeypatch) -> None:
    adapter = KimbinoAdapter()
    pages = {"kaufland": _html("kaufland"), "pepco": _html("pepco")}

    async def fake_fetch(url: str, **kw) -> FetchResult:
        store = url.rstrip("/").rsplit("/", 1)[-1]
        if store in pages:
            return FetchResult(url=url, status=200, text=pages[store], tier=FetchTier.HTTP)
        if store == "lidl":
            return FetchResult(url=url, status=403, text="", tier=FetchTier.HTTP, blocked=True)
        return FetchResult(url=url, status=200, text=_html("mymarket"), tier=FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fake_fetch)
    got = []
    try:
        async for item in adapter.brochures():
            got.append(item)
    except RuntimeError as exc:
        assert "lidl (blocked)" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("a failed store page must make the run incomplete")
    assert {i.chain for i in got} == {"kaufland", "pepco"} and len(got) == 16
