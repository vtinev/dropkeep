"""Pins each structured listing filter used by search and property watches."""

import pytest

from pricewatch.core.models import Listing
from pricewatch.watches.engine import listing_matches_criteria


def _listing(**overrides):
    values = {
        "title": "Двустаен апартамент",
        "description": "Светъл, с гараж",
        "price_eur": 100_000,
        "area_m2": 60,
        "rooms": 2,
        "price_per_m2_eur": 1_667,
        "city": "София",
        "district": "Лозенец",
        "location": "гр. София, Лозенец",
        "condition": "used",
        "seller": "Agency",
    }
    return Listing(**{**values, **overrides})


@pytest.mark.parametrize(
    ("criteria", "expected"),
    [
        ({}, True),
        ({"min_price_eur": 90_000, "max_price_eur": 110_000}, True),
        ({"max_price_eur": 99_999}, False),
        ({"min_area_m2": 61}, False),
        ({"max_rooms": 1}, False),
        ({"min_rooms": 2, "max_rooms": 2}, True),
        ({"max_price_per_m2_eur": 1_600}, False),
        ({"city": "софия"}, True),
        ({"city": "Варна"}, False),
        ({"districts": ["Лозенец", "Център"]}, True),
        ({"districts": ["Младост"]}, False),
        ({"districts": ["", None]}, True),
        ({"condition": "used"}, True),
        ({"condition": "new"}, False),
        ({"exclude_words": ["гараж"]}, False),
        ({"exclude_words": ["мазе"]}, True),
    ],
)
def test_listing_filters(criteria, expected):
    assert listing_matches_criteria(_listing(), criteria) is expected


def test_listings_without_a_value_fail_a_price_per_m2_limit():
    assert not listing_matches_criteria(
        _listing(price_per_m2_eur=None), {"max_price_per_m2_eur": 2_000}
    )
