"""Shared Bulgarian real-estate parsing helpers for the property adapters.

Both portals describe flats with the same handful of Bulgarian idioms
("двустаен", "кв.м", "ет. 3 от 6", "Въведен в експлоатация 2025 г.") but wrap
them in different page structures, so the *site* adapters stay separate while
the *word/regex* knowledge lives here once. Not a generic `scraping/parse.py`
helper because it is specific to BG real estate, not to scraping in general.
"""

from __future__ import annotations

import re
from typing import Any

from pricewatch.core.currency import to_eur
from pricewatch.core.schemas import Filters, RawItem
from pricewatch.core.text import transliterate

# "едностаен"=1 room ... "многостаен"=5+; "гарсониера"/"студио" are colloquial
# 1-room synonyms. Used when a listing gives the room count only as a word.
ROOM_WORDS: dict[str, int] = {
    "едностаен": 1,
    "гарсониера": 1,
    "студио": 1,
    "ателие": 1,
    "двустаен": 2,
    "тристаен": 3,
    "четиристаен": 4,
    "многостаен": 5,
    "петстаен": 5,
}

# Every oblast-capital supported by both built-in property adapters.  This is
# intentionally independent of collected rows: a fresh install must be able to
# start a search outside Sofia before that city exists in the database.
SUPPORTED_CITIES = [
    "Благоевград",
    "Бургас",
    "Варна",
    "Велико Търново",
    "Видин",
    "Враца",
    "Габрово",
    "Добрич",
    "Кърджали",
    "Кюстендил",
    "Ловеч",
    "Монтана",
    "Пазарджик",
    "Перник",
    "Плевен",
    "Пловдив",
    "Разград",
    "Русе",
    "Силистра",
    "Сливен",
    "Смолян",
    "София",
    "Стара Загора",
    "Търговище",
    "Хасково",
    "Шумен",
    "Ямбол",
]


def city_slugs(overrides: dict[str, str] | None = None) -> dict[str, str]:
    """{"велико търново": "veliko-tarnovo", ...}: the supported cities as most
    portals spell them in URLs, plus a portal's own exceptions."""
    slugs = {city.lower(): transliterate(city).replace(" ", "-") for city in SUPPORTED_CITIES}
    return slugs | (overrides or {})


PROPERTY_TYPES = [
    ("apartment", "Apartment"),
    ("studio", "Studio"),
    ("maisonette", "Maisonette"),
    ("house", "House"),
    ("house_floor", "Floor of a house"),
    ("villa", "Villa"),
    ("plot", "Building plot"),
    ("land", "Agricultural land"),
    ("office", "Office"),
    ("shop", "Shop"),
    ("warehouse", "Warehouse"),
    ("garage", "Garage / parking"),
    ("hotel", "Hotel"),
    ("restaurant", "Restaurant"),
    ("industrial", "Industrial property"),
]

_AREA_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:кв\.?\s*м(?:\.|етра)?|м2|m\s*2\b|m²|sq\.?\s*m|квадрата)", re.IGNORECASE
)
_ROOM_DIGIT_RE = re.compile(r"(\d+)\s*-?\s*ста(?:ен|йни|йно|йн)", re.IGNORECASE)
_FLOOR_RE = re.compile(
    r"(Партер|Сутерен)\s*от\s*(\d+)|(\d+)-?\S*?\s*ет\.?\s*от\s*(\d+)", re.IGNORECASE
)
_YEAR_RE = re.compile(r"(19|20)\d{2}")
_CITY_PREFIX_RE = re.compile(r"^(?:(?:град|село)\s+|(?:гр\.|с\.)\s*)", re.IGNORECASE)

_UTILITY_PATTERNS = {
    "water": re.compile(r"\b(?:вода|водоснабд\w*|водопровод\w*|water)\b", re.IGNORECASE),
    "electricity": re.compile(
        r"\b(?:ток|електричеств\w*|електрозахран\w*|electricity)\b", re.IGNORECASE
    ),
}
_UTILITY_NEGATIVE = {
    "water": re.compile(
        r"(?:без|няма)\s+(?:(?:ток|електричество)\s+и\s+)?(?:налична\s+)?вода|вода\s+(?:не\s+е\s+прекарана|няма)",
        re.IGNORECASE,
    ),
    "electricity": re.compile(
        r"(?:без|няма)\s+(?:вода\s+и\s+)?(?:наличен\s+)?ток|ток\s+(?:не\s+е\s+прекаран|няма)",
        re.IGNORECASE,
    ),
}


def _attr_text(value: Any) -> str:
    if isinstance(value, dict):
        return " ".join(f"{key} {_attr_text(item)}" for key, item in value.items())
    if isinstance(value, (list, tuple, set)):
        return " ".join(_attr_text(item) for item in value)
    return "" if value is None else str(value)


def utility_availability(
    title: str | None, description: str | None, attrs: dict[str, Any] | None = None
) -> dict[str, bool | None]:
    """Infer plot utility availability from portal text and structured attributes.

    The result is tri-state: an unmentioned utility stays ``None`` rather than
    being treated as unavailable. Explicit normalized booleans always win.
    """
    attrs = attrs or {}
    text = " ".join(filter(None, (title, description, _attr_text(attrs))))
    result: dict[str, bool | None] = {}
    for name in ("water", "electricity"):
        explicit = attrs.get(f"has_{name}")
        if isinstance(explicit, bool):
            result[name] = explicit
        elif _UTILITY_NEGATIVE[name].search(text):
            result[name] = False
        elif _UTILITY_PATTERNS[name].search(text):
            result[name] = True
        else:
            result[name] = None
    return result


def area_m2(text: str | None) -> float | None:
    if not text:
        return None
    m = _AREA_RE.search(text)
    return float(m.group(1).replace(",", ".")) if m else None


def rooms_from_digit(text: str | None) -> int | None:
    """'2-стаен' / '3-стайни' -> 2 / 3. Bulgarian portals often put the room
    count directly in the title as a digit rather than a word."""
    if not text:
        return None
    m = _ROOM_DIGIT_RE.search(text)
    return int(m.group(1)) if m else None


def rooms_from_word(text: str | None) -> int | None:
    if not text:
        return None
    lowered = text.strip().lower()
    for word, n in ROOM_WORDS.items():
        if word in lowered:
            return n
    return None


def rooms_and_type(title_word: str | None) -> tuple[int | None, str | None]:
    """Given the property-type fragment of a title ('2-СТАЕН', 'Тристаен',
    'Къща', 'МАГАЗИН'), return (rooms, lowercased-type-string)."""
    if not title_word:
        return None, None
    label = title_word.strip().lower()
    rooms = rooms_from_digit(label) or rooms_from_word(label)
    return rooms, label or None


def canonical_property_type(text: str | None) -> str | None:
    """Normalize portal labels and Bulgarian prose to the UI/watch vocabulary."""
    if not text:
        return None
    label = text.strip().lower()
    for marker, canonical in (
        ("гарсониера", "studio"),
        ("студио", "studio"),
        ("ателие", "studio"),
        ("мезонет", "maisonette"),
        ("етаж от къща", "house_floor"),
        ("къща", "house"),
        ("вила", "villa"),
        ("парцел", "plot"),
        ("земя", "land"),
        ("магазин", "shop"),
        ("офис", "office"),
        ("склад", "warehouse"),
        ("гараж", "garage"),
        ("паркомясто", "garage"),
        ("хотел", "hotel"),
        ("ресторант", "restaurant"),
        ("заведение", "restaurant"),
        ("производств", "industrial"),
    ):
        if marker in label:
            return canonical
    if rooms_from_digit(label) or rooms_from_word(label) or "апартамент" in label:
        return "apartment"
    return label if label in {value for value, _ in PROPERTY_TYPES} else None


def floor_and_total(text: str | None) -> tuple[int | None, int | None]:
    """'Партер от 6' -> (0, 6); '3-ти ет. от 4' -> (3, 4)."""
    if not text:
        return None, None
    m = _FLOOR_RE.search(text)
    if not m:
        return None, None
    if m.group(1):
        floor = 0 if m.group(1).lower() == "партер" else -1  # Сутерен = basement
        return floor, int(m.group(2))
    return int(m.group(3)), int(m.group(4))


def year_built(text: str | None) -> int | None:
    if not text:
        return None
    m = _YEAR_RE.search(text)
    return int(m.group(0)) if m else None


def split_location(text: str | None, city_first: bool = True) -> tuple[str | None, str | None]:
    """Split a portal's one-line location string into (city, district).

    Bulgarian portals disagree on the order: imot.bg writes
    'град София, Витоша' (city_first=True, the default); homes.bg writes
    'жк. Лагера, София' - district first, city last (city_first=False).
    A single segment with no comma is always taken as the city.
    """
    if not text:
        return None, None
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if not parts:
        return None, None
    if len(parts) == 1:
        return _CITY_PREFIX_RE.sub("", parts[0]).strip() or None, None
    city_part, district_part = (parts[0], parts[1]) if city_first else (parts[-1], parts[0])
    city = _CITY_PREFIX_RE.sub("", city_part).strip() or None
    return city, district_part


def within_filters(item: RawItem, filters: Filters) -> bool:
    """The checks every property adapter applies to a card after its own URL
    filters: price (in EUR), area, rooms and neighbourhood. A missing value
    fails a minimum - it could be anything - but passes a maximum."""
    from pricewatch.core.property_locations import matches_location

    if filters.region and not matches_location(item, filters.region, filters.city):
        return False
    bounds = (
        (to_eur(item.price, item.currency), filters.min_price_eur, filters.max_price_eur),
        (item.area_m2, filters.min_area_m2, filters.max_area_m2),
        (item.rooms, filters.min_rooms, filters.max_rooms),
    )
    for value, low, high in bounds:
        if low and (value is None or value < low):
            return False
        if high and value is not None and value > high:
            return False
    if not filters.districts:
        return True
    where = f"{item.district or ''} {item.location or ''}".casefold()
    return any(d.casefold() in where for d in filters.districts)
