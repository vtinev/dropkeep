"""Dates as Bulgarian shops and portals print them.

Leaflets write validity as "08.10. - 21.10.2026", "от 19.10. до 25.10.", or
"28.12 - 03.01.2027", often without a year. One rule fills it in everywhere:
the end goes to the year nearest the reference day, and the start to the
end's year - or the one before when it would otherwise come after the end.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

SOFIA = ZoneInfo("Europe/Sofia")

MONTHS = {
    "януари": 1,
    "февруари": 2,
    "март": 3,
    "април": 4,
    "май": 5,
    "юни": 6,
    "юли": 7,
    "август": 8,
    "септември": 9,
    "октомври": 10,
    "ноември": 11,
    "декември": 12,
}

# "08.10. - 21.10.2026", "15,10 – 21,10", "от 20.10 до 26.10", "20.10.2026 г. - 26.10.2026",
# "от 01.10 до петък 07.10" (a weekday may precede the end).
_RANGE_RE = re.compile(
    r"(\d{1,2})[.,](\d{1,2})[.,]?\s*(?:(\d{4})\s*)?(?:г\.?)?\s*(?:-|–|—|до)\s*"
    r"(?:[А-Яа-я]+\s+)?(\d{1,2})[.,](\d{1,2})(?:[.,]\s?(\d{4}))?"
)


def today() -> date:
    """Today in Bulgaria; the container clock is UTC, two or three hours behind."""
    return datetime.now(SOFIA).date()


def nearest_date(day: int, month: int, ref: date) -> date | None:
    """A day.month without a year, placed in whichever year is closest to `ref`."""
    candidates = []
    for year in (ref.year - 1, ref.year, ref.year + 1):
        try:
            candidates.append(date(year, month, day))
        except ValueError:
            continue
    return min(candidates, key=lambda d: abs((d - ref).days)) if candidates else None


def make_range(
    d1: int, m1: int, y1: int | None, d2: int, m2: int, y2: int | None, ref: date | None = None
) -> tuple[date | None, date | None]:
    """(start, end) from day/month/optional-year parts, years filled in by the rule above."""
    try:
        end = date(y2, m2, d2) if y2 else nearest_date(d2, m2, ref or today())
        if end is None:
            return None, None
        if y1:
            return date(y1, m1, d1), end
        start = date(end.year, m1, d1)
        return (start.replace(year=end.year - 1) if start > end else start), end
    except ValueError:
        return None, None


def date_range(text: str | None, ref: date | None = None) -> tuple[date | None, date | None]:
    """The first valid "dd.mm[.yyyy] - dd.mm[.yyyy]" range in `text`."""
    for m in _RANGE_RE.finditer(text or ""):
        d1, m1, y1, d2, m2, y2 = m.groups()
        found = make_range(
            int(d1),
            int(m1),
            int(y1) if y1 else None,
            int(d2),
            int(m2),
            int(y2) if y2 else None,
            ref,
        )
        if found[1]:
            return found
    return None, None


def iso_day(raw: Any) -> date | None:
    """The date in an ISO string or timestamp ("2026-10-28T00:00:00+02:00")."""
    try:
        return date.fromisoformat(str(raw)[:10])
    except (TypeError, ValueError):
        return None
