"""Published dates on second-hand listings, as classifieds print them."""

from datetime import datetime
from pathlib import Path

import pytest

from dropkeep.adapters._dates import SOFIA, posted_date
from dropkeep.adapters.base import get_adapter, load_adapters
from dropkeep.scraping import parse as P

NOW = datetime(2026, 12, 8, 15, 0, tzinfo=SOFIA)
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("днес", datetime(2026, 12, 8, tzinfo=SOFIA)),
        ("днес, 14:05", datetime(2026, 12, 8, 14, 5, tzinfo=SOFIA)),
        ("вчера в 09:30", datetime(2026, 12, 7, 9, 30, tzinfo=SOFIA)),
        ("06 декември", datetime(2026, 12, 6, tzinfo=SOFIA)),
        ("25 декември", datetime(2025, 12, 25, tzinfo=SOFIA)),  # never in the future
        ("Dec 6, 2025", datetime(2025, 12, 6, tzinfo=SOFIA)),
        ("06.12.2025 14:05", datetime(2025, 12, 6, 14, 5, tzinfo=SOFIA)),
        ("преди 3 часа", datetime(2026, 12, 8, 12, 0, tzinfo=SOFIA)),
        ("3 days ago", datetime(2026, 12, 5, 15, 0, tzinfo=SOFIA)),
        ("Публикувана на 12 ноември 2026 г.", datetime(2026, 11, 12, tzinfo=SOFIA)),
    ],
)
def test_published_dates_are_read(raw, expected):
    assert posted_date(raw, NOW) == expected


def test_iso_and_timestamps():
    assert posted_date("2026-12-01T10:00:00Z", NOW).isoformat() == "2026-12-01T10:00:00+00:00"
    assert posted_date(1765000000, NOW) == posted_date("1765000000000", NOW)


@pytest.mark.parametrize("raw", [None, "", "nonsense", "31 февруари"])
def test_unreadable_dates_are_none(raw):
    assert posted_date(raw, NOW) is None


def test_bazar_search_cards_carry_their_published_date():
    load_adapters()
    adapter = get_adapter("bazar")
    tree = P.parse_html((FIXTURES / "bazar_search.html").read_text())
    nodes = tree.css(adapter.config["list"]["item"])
    items = [
        i
        for n in nodes
        if (i := adapter._item_from_node(n, adapter.spec.base_url, "https://bazar.bg/obiavi"))
    ]
    assert items and all(i.posted_at is not None for i in items)
    assert all("posted" not in i.attrs for i in items)
