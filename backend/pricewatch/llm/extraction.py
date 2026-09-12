"""Structured extraction from free text.

Bulgarian classifieds bury the facts that matter - square metres, floor, room
count, year - in prose. Each extractor here tries deterministic Bulgarian/English
regexes first and only calls the LLM for what the regexes missed, so the feature
works with no GPU and gets better with one.
"""

from __future__ import annotations

import contextlib
import re
from typing import Any

from loguru import logger

from pricewatch.core.schemas import Filters, RawItem
from pricewatch.llm.client import llm

# --------------------------------------------------------------------------
# Real-estate vocabulary
# --------------------------------------------------------------------------
ROOM_WORDS = {
    "едностаен": 1, "1-стаен": 1, "гарсониера": 1, "студио": 1, "ателие": 1,
    "двустаен": 2, "2-стаен": 2,
    "тристаен": 3, "3-стаен": 3,
    "четиристаен": 4, "4-стаен": 4,
    "многостаен": 5, "5-стаен": 5,
}

PROPERTY_TYPES = {
    "апартамент": "apartment", "едностаен": "apartment", "двустаен": "apartment",
    "тристаен": "apartment", "четиристаен": "apartment", "многостаен": "apartment",
    "гарсониера": "studio", "студио": "studio", "ателие": "studio",
    "мезонет": "maisonette", "къща": "house", "вила": "villa",
    "етаж от къща": "house_floor", "парцел": "plot", "земеделска земя": "land",
    "магазин": "shop", "офис": "office", "склад": "warehouse", "гараж": "garage",
    "хотел": "hotel", "заведение": "restaurant", "производствено": "industrial",
}

_AREA_RE = re.compile(
    r"(\d{1,4}(?:[.,]\d{1,2})?)\s*(?:кв\.?\s*м|кв\.м|m2|м2|кв\. метра|sq\.?m|квадрата)",
    re.IGNORECASE,
)
_FLOOR_RE = re.compile(r"ет(?:аж)?\.?\s*(\d{1,2})\s*(?:от|/)\s*(\d{1,2})", re.IGNORECASE)
_FLOOR_SIMPLE_RE = re.compile(r"(\d{1,2})\s*-?\s*(?:ти|ри|ви|ми)?\s*ет(?:аж)?\.?", re.IGNORECASE)
_YEAR_RE = re.compile(r"(?:строеж|построена?|година|г\.)\D{0,12}(19\d{2}|20\d{2})", re.IGNORECASE)
_YEAR_BARE_RE = re.compile(r"\b(19[5-9]\d|20[0-3]\d)\s*г\.?", re.IGNORECASE)


def extract_real_estate_regex(text: str) -> dict[str, Any]:
    """Deterministic pass. Always run; the LLM only fills the gaps."""
    out: dict[str, Any] = {}
    if not text:
        return out
    lowered = text.lower()

    if match := _AREA_RE.search(text):
        try:
            area = float(match.group(1).replace(",", "."))
            if 5 <= area <= 10000:
                out["area_m2"] = area
        except ValueError:
            pass

    for word, count in ROOM_WORDS.items():
        if word in lowered:
            out["rooms"] = count
            break
    else:
        if match := re.search(r"(\d)\s*-?\s*ста(?:ен|йн)", lowered):
            out["rooms"] = int(match.group(1))

    for word, canonical in PROPERTY_TYPES.items():
        if word in lowered:
            out["property_type"] = canonical
            out["property_type_bg"] = word
            break

    if match := _FLOOR_RE.search(text):
        out["floor"] = int(match.group(1))
        out["total_floors"] = int(match.group(2))
    elif match := _FLOOR_SIMPLE_RE.search(text):
        floor = int(match.group(1))
        if 0 < floor <= 60:
            out["floor"] = floor

    for pattern in (_YEAR_RE, _YEAR_BARE_RE):
        if match := pattern.search(text):
            year = int(match.group(1))
            if 1900 <= year <= 2035:
                out["year_built"] = year
                break

    # Construction type is a real price driver in the Bulgarian market.
    for marker, value in (
        ("тухла", "brick"), ("тухлена", "brick"), ("епк", "epk"), ("пк", "pk"),
        ("панел", "panel"), ("гредоред", "timber"), ("масивна", "solid"),
    ):
        if marker in lowered:
            out["construction"] = value
            break

    if "обзаведен" in lowered:
        out["furnished"] = "необзаведен" not in lowered
    if any(w in lowered for w in ("асансьор", "elevator")):
        out["elevator"] = True
    if any(w in lowered for w in ("паркомясто", "гараж", "парко място")):
        out["parking"] = True

    return out


_RE_SCHEMA = {
    "type": "object",
    "properties": {
        "area_m2": {"type": ["number", "null"]},
        "rooms": {"type": ["integer", "null"]},
        "floor": {"type": ["integer", "null"]},
        "total_floors": {"type": ["integer", "null"]},
        "year_built": {"type": ["integer", "null"]},
        "property_type": {"type": ["string", "null"]},
        "district": {"type": ["string", "null"]},
        "city": {"type": ["string", "null"]},
        "construction": {"type": ["string", "null"]},
        "furnished": {"type": ["boolean", "null"]},
    },
    "required": [],
}

_RE_SYSTEM = (
    "You extract structured facts from Bulgarian real-estate adverts. Return only "
    "values actually stated in the text; use null for anything not stated. Never "
    "guess. area_m2 is the built-up area in square metres. property_type must be "
    "one of: apartment, studio, maisonette, house, villa, plot, land, shop, "
    "office, warehouse, garage, other."
)


async def extract_real_estate(text: str, *, use_llm: bool = True) -> dict[str, Any]:
    """Regex first, LLM for whatever is still missing."""
    found = extract_real_estate_regex(text)
    wanted = ("area_m2", "rooms", "floor", "total_floors", "year_built", "property_type", "district")
    missing = [k for k in wanted if found.get(k) is None]
    if not missing or not use_llm or not text.strip():
        return found

    out = await llm.generate_json(
        f"Advert:\n{text[:3000]}\n\nExtract the structured fields.", _RE_SCHEMA, system=_RE_SYSTEM
    )
    if not out:
        return found
    for key, value in out.items():
        if value is not None and found.get(key) is None:
            found[key] = value
    if isinstance(found.get("area_m2"), int | float) and not (5 <= found["area_m2"] <= 10000):
        found.pop("area_m2")
    return found


async def enrich_listing_item(item: RawItem, *, use_llm: bool = True) -> RawItem:
    """Fill a real-estate RawItem's structured fields from its own free text."""
    blob = " ".join(filter(None, [item.title, item.description]))
    if not blob.strip():
        return item
    facts = await extract_real_estate(blob, use_llm=use_llm)
    for field in ("area_m2", "rooms", "floor", "total_floors", "year_built"):
        if getattr(item, field, None) is None and facts.get(field) is not None:
            setattr(item, field, facts[field])
    if facts.get("property_type"):
        # Portal adapters often expose a raw label such as "2-СТАЕН". Keep
        # that source value, but use one canonical type for filtering.
        if item.property_type and item.property_type != facts["property_type"]:
            item.attrs = {**item.attrs, "property_type_source": item.property_type}
        item.property_type = facts["property_type"]
    if not item.district and facts.get("district"):
        item.district = facts["district"]
    if not item.city and facts.get("city"):
        item.city = facts["city"]
    extra = {
        k: v
        for k, v in facts.items()
        if k not in {"area_m2", "rooms", "floor", "total_floors", "year_built", "property_type", "district", "city"}
    }
    if extra:
        item.attrs = {**item.attrs, **extra}
    return item


# --------------------------------------------------------------------------
# Query understanding
# --------------------------------------------------------------------------
_QUERY_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string"},
        "max_price_eur": {"type": ["number", "null"]},
        "min_price_eur": {"type": ["number", "null"]},
        "condition": {"type": ["string", "null"], "enum": ["new", "used", "refurbished", None]},
        "category": {"type": ["string", "null"]},
        "city": {"type": ["string", "null"]},
    },
    "required": ["query"],
}

_QUERY_SYSTEM = (
    "You turn a shopping search phrase (Bulgarian and/or English) into structured "
    "filters. 'query' must contain only the product terms, with price and "
    "condition words removed. Prices may be written in лв/BGN or EUR - convert BGN "
    "to EUR by dividing by 1.95583. Use null for anything not stated."
)

_PRICE_HINT_RE = re.compile(
    r"(?:до|под|max|under|below)\s*(\d[\d\s.,]*)\s*(лв|bgn|eur|евро|€)?", re.IGNORECASE
)
_MIN_PRICE_RE = re.compile(r"(?:от|над|min|over|above)\s*(\d[\d\s.,]*)\s*(лв|bgn|eur|евро|€)?", re.IGNORECASE)


def parse_query_regex(text: str) -> tuple[str, Filters]:
    """Deterministic query parsing - good enough that the LLM is optional."""
    from pricewatch.core.currency import to_eur
    from pricewatch.core.enums import Condition

    filters = Filters()
    remaining = text

    def _amount(match: re.Match) -> float | None:
        raw = match.group(1).replace(" ", "").replace(",", ".").rstrip(".")
        try:
            value = float(raw)
        except ValueError:
            return None
        unit = (match.group(2) or "").lower()
        currency = "BGN" if unit in {"лв", "bgn"} else "EUR"
        converted = to_eur(value, currency)
        return float(converted) if converted is not None else None

    if (match := _PRICE_HINT_RE.search(remaining)) and (value := _amount(match)) is not None:
        filters.max_price_eur = value
        remaining = remaining.replace(match.group(0), " ")
    if (match := _MIN_PRICE_RE.search(remaining)) and (value := _amount(match)) is not None:
        filters.min_price_eur = value
        remaining = remaining.replace(match.group(0), " ")

    lowered = remaining.lower()
    for markers, condition in (
        (("втора ръка", "втора употреба", "употребяван", "used", "second hand"), Condition.USED),
        (("нов", "new", "чисто нов"), Condition.NEW),
        (("реновиран", "refurbished", "refurb"), Condition.REFURBISHED),
    ):
        if any(m in lowered for m in markers):
            filters.condition = condition
            for m in markers:
                remaining = re.sub(re.escape(m), " ", remaining, flags=re.IGNORECASE)
            break

    cleaned = " ".join(remaining.split())
    return cleaned or text, filters


async def parse_query(text: str, *, use_llm: bool = True) -> tuple[str, Filters]:
    """Turn 'iphone 15 pro 256 до 900лв втора ръка' into a query plus filters."""
    query, filters = parse_query_regex(text)
    if not use_llm:
        return query, filters

    out = await llm.generate_json(f"Search phrase: {text}", _QUERY_SCHEMA, system=_QUERY_SYSTEM)
    if not out:
        return query, filters

    from pricewatch.core.enums import Condition

    llm_query = str(out.get("query") or "").strip()
    if llm_query:
        query = llm_query
    if filters.max_price_eur is None and out.get("max_price_eur"):
        candidate = float(out["max_price_eur"])
        # Preserve an explicit deterministic lower bound when a model mirrors
        # it into both fields instead of inventing an exact-price constraint.
        if filters.min_price_eur is None or candidate > filters.min_price_eur:
            filters.max_price_eur = candidate
    if filters.min_price_eur is None and out.get("min_price_eur"):
        candidate = float(out["min_price_eur"])
        # "до 180000" is occasionally interpreted by small local models as
        # both min and max. The explicit regex-derived upper bound wins.
        if filters.max_price_eur is None or candidate < filters.max_price_eur:
            filters.min_price_eur = candidate
    if filters.condition is None and out.get("condition"):
        with contextlib.suppress(ValueError):
            filters.condition = Condition(out["condition"])
    if out.get("city"):
        filters.city = str(out["city"])
    if out.get("category"):
        filters.category = str(out["category"])
    return query, filters


# --------------------------------------------------------------------------
# Self-healing extraction when selectors break
# --------------------------------------------------------------------------
_ITEM_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "price": {"type": ["number", "null"]},
        "currency": {"type": ["string", "null"]},
        "in_stock": {"type": ["boolean", "null"]},
        "brand": {"type": ["string", "null"]},
        "description": {"type": ["string", "null"]},
    },
    "required": ["title"],
}

_ITEM_SYSTEM = (
    "You read the visible text of one product or advert page and extract its "
    "details. Return the single main product of the page, never a related or "
    "recommended item. price is the current selling price as a number with no "
    "currency symbol or thousands separators."
)


def html_to_text(html: str, limit: int = 6000) -> str:
    """Strip a page to readable text for the LLM fallback."""
    from selectolax.parser import HTMLParser

    tree = HTMLParser(html)
    for tag in ("script", "style", "noscript", "svg", "iframe", "header", "footer", "nav"):
        for node in tree.css(tag):
            node.decompose()
    body = tree.body or tree.root
    if body is None:
        return ""
    text = body.text(deep=True, separator="\n")
    lines = [ln.strip() for ln in text.splitlines()]
    return "\n".join([ln for ln in lines if ln])[:limit]


async def extract_item_from_html(html: str, url: str) -> RawItem | None:
    """Last-resort extraction used when a site redesign breaks an adapter.

    The run that uses this is recorded as degraded so the UI can prompt for a
    selector fix rather than silently drifting on LLM output forever.
    """
    if not await llm.available():
        return None
    text = html_to_text(html)
    if not text:
        return None
    out = await llm.generate_json(
        f"URL: {url}\n\nPage text:\n{text}", _ITEM_SCHEMA, system=_ITEM_SYSTEM
    )
    if not out or not out.get("title"):
        return None

    from pricewatch.scraping.parse import canonical_url, id_from_url

    try:
        return RawItem(
            external_id=id_from_url(url),
            url=canonical_url(url),
            title=str(out["title"]),
            price=float(out["price"]) if out.get("price") is not None else None,
            currency=str(out.get("currency") or "EUR"),
            in_stock=bool(out.get("in_stock", True)),
            brand=out.get("brand"),
            description=out.get("description"),
            raw={"extracted_by": "llm"},
        )
    except Exception as exc:
        logger.warning("LLM extraction produced an unusable item for {}: {}", url, exc)
        return None
