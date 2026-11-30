"""Place listings on the map by the area their advert names, not by exact address.

``bg_places.json`` is a static list of neighbourhood, quarter and village centres
for each supported city, built once from OpenStreetMap data
(© OpenStreetMap contributors, ODbL) by ``scripts/build_places.py``. Matching is
local and offline: a listing's district text, or failing that its location and
title, is looked up in its city's list.
"""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass
from functools import cache, lru_cache
from pathlib import Path

_DATA = Path(__file__).with_name("bg_places.json")

# Bulgarian area prefixes: ж.к., кв., м-т, м., к.к., с.о., вз, с., гр., р-н ...
_PREFIX_RE = re.compile(
    r"^(?:ж\.?\s*к\.?|жк|кв\.?|квартал|м-т|мт|м\.|местност|мест\.|к\.\s*к\.|кк|"
    r"с\.\s*о\.|со|в\.?\s*з\.|вз|с\.|село|гр\.|град|р-н|район)(?:\s+|(?<=\.))",
    re.IGNORECASE,
)
_TRAILING_NUMBER_RE = re.compile(r"\s+\d+[а-я]?$")
# Place types worth spotting inside free text. Field names ("locality") are
# often ordinary words, so they only match the explicit district field.
_TEXT_TYPES = {"suburb", "quarter", "neighbourhood", "village", "town", "hamlet"}
_TYPE_RANK = {"suburb": 0, "quarter": 1, "neighbourhood": 2, "town": 3, "village": 4, "hamlet": 5}


def area_key(text: str | None) -> str:
    """Normalise an area name so "кв. Виница", "Виница" and "ВИНИЦА" agree."""
    if not text:
        return ""
    value = text.casefold().replace("ё", "е").strip()
    value = re.sub(r"\(.*?\)", " ", value).strip()
    for _ in range(3):
        stripped = _PREFIX_RE.sub("", value, count=1).strip()
        if stripped == value:
            break
        value = stripped
    value = re.sub(r"[^\w\s]", " ", value)
    return re.sub(r"\s+", " ", value).strip()


@dataclass(frozen=True)
class Place:
    name: str
    lat: float
    lon: float
    kind: str


@dataclass(frozen=True)
class Located:
    city: str
    area: str | None  # None when only the city is known
    lat: float
    lon: float

    @property
    def key(self) -> str:
        return f"{self.city}|{self.area or ''}"


@dataclass
class _City:
    name: str
    center: tuple[float, float]
    places: dict[str, Place]
    text_pattern: re.Pattern[str] | None


@cache
def _cities() -> dict[str, _City]:
    if not _DATA.exists():
        return {}
    raw = json.loads(_DATA.read_text(encoding="utf-8"))
    cities: dict[str, _City] = {}
    for name, data in raw.items():
        city_key = area_key(name)
        places: dict[str, Place] = {}
        for item in data.get("places", []):
            place = Place(item["name"], item["lat"], item["lon"], item.get("type", "locality"))
            for alias in [item["name"], *item.get("aliases", [])]:
                key = area_key(alias)
                if not key or key == city_key:
                    continue
                current = places.get(key)
                if current is None or _TYPE_RANK.get(place.kind, 9) < _TYPE_RANK.get(
                    current.kind, 9
                ):
                    places[key] = place
        text_keys = sorted(
            (k for k, p in places.items() if p.kind in _TEXT_TYPES and len(k) >= 4),
            key=len,
            reverse=True,
        )
        pattern = (
            re.compile(r"(?<!\w)(" + "|".join(map(re.escape, text_keys)) + r")(?!\w)")
            if text_keys
            else None
        )
        cities[city_key] = _City(name, (data["center"][0], data["center"][1]), places, pattern)
    return cities


def _city(city: str | None) -> _City | None:
    return _cities().get(area_key(city)) if city else None


@lru_cache(maxsize=8192)
def match_area(city: str, district: str) -> str | None:
    """The place key one district string refers to, or None."""
    city_key = area_key(city)
    entry = _cities().get(city_key)
    key = area_key(district)
    if entry is None or not key or key == city_key:
        return None
    places = entry.places
    for candidate in (key, _TRAILING_NUMBER_RE.sub("", key)):
        if candidate in places:
            return candidate
    close = difflib.get_close_matches(key, list(places), n=1, cutoff=0.86)
    if close:
        return close[0]
    # "Цветен" for "Цветен квартал": a shortened name that fits exactly one place.
    longer = [k for k in places if k.startswith(key + " ")] if len(key) >= 4 else []
    if len(longer) == 1:
        return longer[0]
    # "Боровец север" style values: a known place plus a suffix.
    words = key.split()
    for size in range(len(words) - 1, 0, -1):
        head = " ".join(words[:size])
        if len(head) >= 4 and head in places:
            return head
    return None


def _scan(entry: _City, *texts: str | None) -> str | None:
    if entry.text_pattern is None:
        return None
    for text in texts:
        if text:
            found = entry.text_pattern.search(area_key(text))
            if found:
                return found.group(1)
    return None


# The map places up to 10 000 listings per request, mostly with the same few
# hundred city/district/location strings.
@lru_cache(maxsize=16384)
def locate_listing(
    city: str | None, district: str | None, location: str | None = None, title: str | None = None
) -> Located | None:
    """Where a listing belongs on the map: its area centre, else its city centre."""
    entry = _city(city)
    if entry is None:
        return None
    key = match_area(entry.name, district) if district else None
    if key is None:
        key = _scan(entry, location, title)
    if key is None:
        return Located(entry.name, None, *entry.center)
    place = entry.places[key]
    return Located(entry.name, place.name, place.lat, place.lon)
