"""Bulgarian leaflet dates: one parser and one year rule for every chain."""

from datetime import date

import pytest

from pricewatch.adapters._dates import date_range, iso_day, nearest_date

REF = date(2026, 10, 19)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Burlex / My Market
        ("Актуална брошура 15.10 – 21.10.2026", (date(2026, 10, 15), date(2026, 10, 21))),
        ("Брошура Май Маркет 08.10. - 21.10.2026 г.", (date(2026, 10, 8), date(2026, 10, 21))),
        ("20.10 - 26.10.2026", (date(2026, 10, 20), date(2026, 10, 26))),
        ("от 20.10 до 26.10", (date(2026, 10, 20), date(2026, 10, 26))),
        ("20.10.2026 - 26.10.2026", (date(2026, 10, 20), date(2026, 10, 26))),
        ("28.12 - 03.01.2027", (date(2026, 12, 28), date(2027, 1, 3))),
        # Billa: commas, weekday names
        ("от четвъртък 15,10, до сряда 21,10,2026 г.", (date(2026, 10, 15), date(2026, 10, 21))),
        ("BG weekly Digital Leaflet 15.10.-21.10.2026", (date(2026, 10, 15), date(2026, 10, 21))),
        ("от петък 16.10. до неделя 18.10.", (date(2026, 10, 16), date(2026, 10, 18))),
        # Lidl / Home Max
        ("от 19.10. до 25.10.", (date(2026, 10, 19), date(2026, 10, 25))),
        ("19.10.2026 – 15.11.2026", (date(2026, 10, 19), date(2026, 11, 15))),
        ("За периода 07.10 - 03.11.2026", (date(2026, 10, 7), date(2026, 11, 3))),
        ("За периода 22.12 - 05.01.2027", (date(2026, 12, 22), date(2027, 1, 5))),
        # A price range before the dates is skipped, not mistaken for 99 February.
        ("2,99 - 3,49 лв, 20.10 - 26.10", (date(2026, 10, 20), date(2026, 10, 26))),
        ("без дати", (None, None)),
        ("", (None, None)),
    ],
)
def test_date_range(text, expected) -> None:
    assert date_range(text, REF) == expected


def test_a_missing_year_is_the_one_nearest_today() -> None:
    # A December-January leaflet read either side of New Year.
    assert date_range("от 28.12. до 03.01.", date(2026, 12, 20)) == (
        date(2026, 12, 28),
        date(2027, 1, 3),
    )
    assert date_range("от 28.12. до 03.01.", date(2027, 1, 2)) == (
        date(2026, 12, 28),
        date(2027, 1, 3),
    )
    assert nearest_date(3, 1, date(2026, 12, 30)) == date(2027, 1, 3)
    assert nearest_date(28, 12, date(2027, 1, 2)) == date(2026, 12, 28)
    assert nearest_date(31, 2, REF) is None


def test_iso_day() -> None:
    assert iso_day("2026-10-28T00:00:00+02:00") == date(2026, 10, 28)
    assert iso_day("2026-10-28") == date(2026, 10, 28)
    assert iso_day(None) is None and iso_day("soon") is None and iso_day("") is None
