"""Burlex adapter: saved live offers page and brochures API (no network)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from pricewatch.adapters.promo_burlex import (
    BurlexAdapter,
    nearest_date,
    parse_brochures_api,
    parse_date_range,
    parse_offers,
)

FIXTURES = Path(__file__).parents[1] / "pricewatch/adapters/fixtures"
REF = date(2026, 10, 19)


def _offers() -> str:
    return (FIXTURES / "promo_burlex_offers.html").read_text(encoding="utf-8")


def _brochures() -> str:
    return (FIXTURES / "promo_burlex_brochures.json").read_text(encoding="utf-8")


def test_offers_page_yields_every_priced_card() -> None:
    items = parse_offers(_offers(), REF)
    assert len(items) == 9
    assert len({i.external_id for i in items}) == len(items)
    assert all(i.chain == "burlex" and i.currency == "EUR" for i in items)
    assert all(i.price and i.old_price and i.old_price > i.price for i in items)
    assert all((i.valid_from, i.valid_to) == (date(2026, 10, 15), date(2026, 10, 21)) for i in items)
    assert all(i.image_url and i.image_url.startswith("https://burlex.bg/wp-content/") for i in items)


def test_known_offer_fields() -> None:
    item = next(i for i in parse_offers(_offers(), REF) if i.raw["post_id"] == "14708")
    assert item.title == "Кафе Gimoka"
    assert (item.price, item.old_price, item.unit) == (4.39, 5.19, "бр.")
    assert item.url == "https://burlex.bg/products/kafe-gimoka/"
    assert item.external_id == "14708-2026-10-15"
    pork = next(i for i in parse_offers(_offers(), REF) if i.title == "Свински гърди")
    assert pork.unit == "кг"
    wine = next(i for i in parse_offers(_offers(), REF) if i.title.startswith("Вино"))
    assert wine.title == "Вино Mouse&Elephant"  # entity decoded


def test_cards_without_price_are_ignored() -> None:
    recipe = (
        '<article class="wpgb-card wpgb-card-7 wpgb-post-1"><div class="caro_title">Мусака</div>'
        "</article>"
    )
    assert parse_offers(recipe, REF) == []


def test_brochure_from_rest_api() -> None:
    (item,) = parse_brochures_api(_brochures(), REF)
    assert item.chain == "burlex" and item.external_id == "14687"
    assert item.title == "Актуална брошура 15.10 – 21.10.2026"
    assert item.url == "https://burlex.bg/brochures/predstoyastha-broshura-15-10-21-10-2026/"
    assert item.pdf_url == "https://burlex.bg/wp-content/uploads/2026/10/online-sait.pdf"
    assert item.cover_url == "https://burlex.bg/wp-content/uploads/2026/10/01.jpg"
    assert (item.valid_from, item.valid_to) == (date(2026, 10, 15), date(2026, 10, 21))
    assert parse_brochures_api("not json") == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Актуална брошура 15.10 – 21.10.2026", (date(2026, 10, 15), date(2026, 10, 21))),
        ("Брошура Май Маркет 08.10. - 21.10.2026 г.", (date(2026, 10, 8), date(2026, 10, 21))),
        ("20.10 - 26.10.2026", (date(2026, 10, 20), date(2026, 10, 26))),
        ("от 20.10 до 26.10", (date(2026, 10, 20), date(2026, 10, 26))),
        ("20.10.2026 - 26.10.2026", (date(2026, 10, 20), date(2026, 10, 26))),
        ("28.12 - 03.01.2027", (date(2026, 12, 28), date(2027, 1, 3))),
        ("без дати", (None, None)),
    ],
)
def test_parse_date_range(text, expected) -> None:
    assert parse_date_range(text, REF) == expected


def test_nearest_date_crosses_new_year() -> None:
    assert nearest_date(3, 1, date(2026, 12, 30)) == date(2027, 1, 3)
    assert nearest_date(28, 12, date(2027, 1, 2)) == date(2026, 12, 28)
    assert nearest_date(31, 2, REF) is None


def test_spec() -> None:
    spec = BurlexAdapter.spec
    assert spec.slug == "promo_burlex" and spec.kind == "chain"
    assert BurlexAdapter.chains == ("burlex",)
