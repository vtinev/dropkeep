"""BILLA chain adapter over pages captured from ssbbilla.site, billa.bg and Publitas."""

from __future__ import annotations

from datetime import date

from dropkeep.adapters.promo_billa import (
    BillaPromoAdapter,
    parse_catalog_links,
    parse_publitas_data,
    parse_publitas_embeds,
    parse_ssb_catalog,
    publitas_data_url,
)
from dropkeep.core.enums import FetchTier
from dropkeep.scraping.fetcher import FetchResult
from tests.conftest import FIXTURES as FIX

SSB = (FIX / "promo_billa_ssb.html").read_text(encoding="utf-8")
PAGE = (FIX / "promo_billa_brochure_page.html").read_text(encoding="utf-8")
PUBLITAS = (FIX / "promo_billa_publitas.json").read_text(encoding="utf-8")


def test_weekly_catalogue_yields_priced_offers() -> None:
    items = parse_ssb_catalog(SSB)
    assert len(items) >= 250
    assert len({i.external_id for i in items}) == len(items)
    assert all(i.chain == "billa" and i.currency == "EUR" and i.price for i in items)
    assert sum(1 for i in items if i.old_price) >= 200
    assert all(i.old_price is None or i.old_price > i.price for i in items)
    assert all(i.valid_to and i.valid_to.year == 2026 for i in items)


def test_known_offer_fields() -> None:
    item = next(i for i in parse_ssb_catalog(SSB) if i.title == "Hochland крема сирене 2 х 200 г")
    assert item.price == 3.79 and item.old_price == 5.57
    assert item.unit == "2 х 200 г"
    assert item.valid_from == date(2026, 10, 15) and item.valid_to == date(2026, 10, 21)
    assert item.loyalty is None
    assert "Кинг оферти" in (item.description or "")


def test_card_only_and_multibuy_offers() -> None:
    items = parse_ssb_catalog(SSB)
    lenor = next(i for i in items if i.title.startswith("Lenor Промопакет"))
    assert lenor.loyalty == "BILLA Card" and lenor.price == 7.39 and lenor.old_price == 9.71
    assert sum(1 for i in items if i.loyalty == "BILLA App") >= 5
    beans = next(i for i in items if "Luengo" in i.title)  # price only in the text
    assert beans.title.startswith("1+1 Luengo")
    assert (beans.price, beans.old_price, beans.unit) == (1.99, 3.98, "2 бр.")


def test_section_and_item_validity_override_the_brochure_period() -> None:
    items = parse_ssb_catalog(SSB)
    oil = next(i for i in items if "Clever Слънчогледово олио" in i.title)
    assert (oil.valid_from, oil.valid_to) == (date(2026, 10, 19), date(2026, 10, 21))
    two_week = [i for i in items if i.valid_from == date(2026, 10, 8)]
    assert len(two_week) >= 20  # "Двуседмична валидност от 08.10. до 21.10.2026 г."


def test_catalogue_tabs_and_brochure() -> None:
    links = parse_catalog_links(SSB)
    assert links[0] == "https://ssbbilla.site/catalog/sedmichna-broshura"
    assert "https://ssbbilla.site/catalog/predstoyashta-broshura" in links

    [(url, title)] = parse_publitas_embeds(PAGE)
    assert url.startswith("https://view.publitas.com/billa-bulgaria/bg_weekly_digital_leaflet_")
    assert publitas_data_url(url) == url.rstrip("/") + "/data.json"

    item = parse_publitas_data(PUBLITAS, "billa", title)
    assert item is not None
    assert item.external_id == "3427884"
    assert item.title == "Седмична брошура 15.10 - 21.10.2026"
    assert item.page_count == 42
    assert item.pdf_url and ".pdf" in item.pdf_url
    assert item.cover_url and item.cover_url.startswith("https://view.publitas.com/screenshots?")
    assert (item.valid_from, item.valid_to) == (date(2026, 10, 15), date(2026, 10, 21))


def _stub(adapter: BillaPromoAdapter, pages: dict[str, str], calls: list[str]) -> None:
    async def fetch(url: str, **_kw) -> FetchResult:
        calls.append(url)
        body = next((v for k, v in pages.items() if url.startswith(k)), "")
        return FetchResult(url=url, status=200 if body else 404, text=body, tier=FetchTier.HTTP)

    adapter.fetch = fetch  # type: ignore[method-assign]


async def test_adapter_wiring() -> None:
    adapter = BillaPromoAdapter()
    calls: list[str] = []
    _stub(
        adapter,
        {
            "https://ssbbilla.site/catalog/predstoyashta": "<html><body>empty</body></html>",
            "https://ssbbilla.site/": SSB,
            "https://www.billa.bg/promocii/sedmichna-broshura": PAGE,
            "https://view.publitas.com/": PUBLITAS,
        },
        calls,
    )
    promos = [i async for i in adapter.promotions()]
    assert len(promos) >= 250
    assert calls.count("https://ssbbilla.site/") == 1
    assert not any(c.endswith("/catalog/sedmichna-broshura") for c in calls)  # reused root
    brochures = [b async for b in adapter.brochures()]
    assert [b.external_id for b in brochures] == ["3427884"]
    assert not adapter.degraded
    assert len(calls) <= 6


async def test_empty_weekly_tab_with_a_seasonal_catalogue_is_not_degraded() -> None:
    """BILLA can leave the weekly tab empty while a seasonal catalogue carries the offers."""
    adapter = BillaPromoAdapter()
    empty_root = (
        SSB.split('<div class="productSection', 1)[0] + '<div class="productSection"></div>'
    )
    seasonal = "https://ssbbilla.site/catalog/pre-xmas-catalogue"
    _stub(
        adapter,
        {
            "https://ssbbilla.site/catalog/pre-xmas-catalogue": SSB,
            "https://ssbbilla.site/catalog/predstoyashta": "<html><body>empty</body></html>",
            "https://ssbbilla.site/": empty_root.replace(
                '<div class="buttons">', f'<div class="buttons"><a href="{seasonal}">Коледа</a>'
            ),
        },
        [],
    )
    promos = [i async for i in adapter.promotions()]
    assert promos
    assert not adapter.degraded


async def test_no_offers_in_any_catalogue_is_degraded() -> None:
    adapter = BillaPromoAdapter()
    empty_root = (
        SSB.split('<div class="productSection', 1)[0] + '<div class="productSection"></div>'
    )
    _stub(adapter, {"https://ssbbilla.site/": empty_root}, [])
    assert [i async for i in adapter.promotions()] == []
    assert adapter.degraded
