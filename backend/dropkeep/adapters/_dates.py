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


# -- "published" dates on classifieds -------------------------------------------

_EN_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ),
        start=1,
    )
    for name in names
}
_ALL_MONTHS = {**MONTHS, **_EN_MONTHS}
_TIME = r"(?:[\s,в]*(\d{1,2}):(\d{2}))?"
_RELATIVE_DAY = re.compile(r"^\s*(днес|today|вчера|yesterday)\b" + _TIME, re.I)
_AGO = re.compile(
    r"(?:преди\s+)?(\d+|един|една|an?|one)\s*"
    r"(мин|minute|min|час|hour|hr|ден|дни|day|седмиц|week|месец|month)\w*"
    r"(?:\s+ago)?",
    re.I,
)
_DAY_MONTH = re.compile(r"(\d{1,2})\s+([A-Za-zА-Яа-я]+)\.?,?\s*(\d{4})?(?:\s*г\.?)?" + _TIME)
_MONTH_DAY = re.compile(r"([A-Za-z]+)\.?\s+(\d{1,2}),?\s*(\d{4})?" + _TIME)
_NUMERIC = re.compile(r"(\d{1,2})[./](\d{1,2})[./](\d{4})" + _TIME)
_AGO_UNITS = {
    "мин": 60,
    "min": 60,
    "час": 3600,
    "hou": 3600,
    "hr": 3600,
    "ден": 86400,
    "дни": 86400,
    "day": 86400,
    "сед": 604800,
    "wee": 604800,
    "мес": 2592000,
    "mon": 2592000,
}


def _at(day: date, hour: str | None, minute: str | None) -> datetime:
    return datetime(day.year, day.month, day.day, int(hour or 0), int(minute or 0), tzinfo=SOFIA)


def _latest_past(day: int, month: int, now: datetime) -> date | None:
    """A day.month without a year: the most recent one not after today."""
    for year in (now.year, now.year - 1):
        try:
            found = date(year, month, day)
        except ValueError:
            continue
        if found <= now.date():
            return found
    return None


def posted_date(raw: Any, now: datetime | None = None) -> datetime | None:
    """When a listing was published, from the forms classifieds print it in.

    Handles ISO strings, Unix timestamps, "днес 14:05" / "today", "вчера" /
    "yesterday", "преди 3 часа" / "3 hours ago", "06 декември [2025]", "Dec 6, 2025"
    and "06.12.2025 14:05". A date without a year is the most recent past one.
    """
    now = now or datetime.now(SOFIA)
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        seconds = raw / 1000 if raw > 10**11 else raw
        return datetime.fromtimestamp(seconds, SOFIA)
    text = " ".join(str(raw).split())
    if re.fullmatch(r"\d{10,13}", text):
        return posted_date(int(text), now)
    if re.match(r"\d{4}-\d{2}-\d{2}", text):
        try:
            found = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            day = iso_day(text)
            return _at(day, None, None) if day else None
        return found if found.tzinfo else found.replace(tzinfo=SOFIA)
    lowered = text.casefold()
    if m := _RELATIVE_DAY.match(lowered):
        word, hour, minute = m.groups()
        day = now.date()
        if word in {"вчера", "yesterday"}:
            day = date.fromordinal(day.toordinal() - 1)
        return _at(day, hour, minute)
    if m := _NUMERIC.search(text):
        d, mo, y, hour, minute = m.groups()
        try:
            return _at(date(int(y), int(mo), int(d)), hour, minute)
        except ValueError:
            return None
    for pattern, order in ((_DAY_MONTH, "dm"), (_MONTH_DAY, "md")):
        for m in pattern.finditer(text):
            first, second, year, hour, minute = m.groups()
            day_text, month_name = (first, second) if order == "dm" else (second, first)
            month = _ALL_MONTHS.get(month_name.casefold().rstrip("."))
            if not month:
                continue
            try:
                found = (
                    date(int(year), month, int(day_text))
                    if year
                    else _latest_past(int(day_text), month, now)
                )
            except ValueError:
                continue
            if found:
                return _at(found, hour, minute)
    if m := _AGO.search(lowered):
        amount, unit = m.groups()
        count = int(amount) if amount.isdigit() else 1
        seconds = next((v for k, v in _AGO_UNITS.items() if unit.startswith(k)), None)
        if seconds:
            return datetime.fromtimestamp(now.timestamp() - count * seconds, SOFIA)
    return None
