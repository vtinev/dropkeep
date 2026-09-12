"""HTML/JSON parsing helpers shared by every adapter.

The most valuable helper here is `extract_jsonld_product`: the large majority of
e-commerce and classifieds sites publish schema.org Product/Offer (or their
Next.js `__NEXT_DATA__` blob) right in the HTML, which is far more stable than
CSS selectors. Adapters should try structured data first and hand-written
selectors second.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urljoin, urlparse, urlunparse

from price_parser import Price
from selectolax.parser import HTMLParser, Node

_WS = re.compile(r"\s+")
_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "gclid", "fbclid", "msclkid", "ref", "_ga", "yclid", "igshid",
}


def parse_html(html: str) -> HTMLParser:
    return HTMLParser(html)


def text_of(node: Node | None, default: str = "") -> str:
    if node is None:
        return default
    return _WS.sub(" ", node.text(deep=True, separator=" ")).strip() or default


def select_text(tree: HTMLParser | Node, selector: str, default: str = "") -> str:
    """First match's text for any of `selector` (comma-separated fallbacks)."""
    for part in [s.strip() for s in selector.split("||") if s.strip()]:
        node = tree.css_first(part)
        if node is not None:
            value = text_of(node)
            if value:
                return value
    return default


def select_attr(
    tree: HTMLParser | Node, selector: str, attr: str, default: str | None = None
) -> str | None:
    for part in [s.strip() for s in selector.split("||") if s.strip()]:
        node = tree.css_first(part)
        if node is not None:
            value = node.attributes.get(attr)
            if value:
                return value.strip()
    return default


def parse_price(raw: str | float | int | None, currency_hint: str | None = None) -> tuple[float | None, str]:
    """Parse a messy price string into (amount, ISO currency).

    Handles both decimal conventions - '1.299,00 лв.' and '1,299.00 EUR' - by
    inspecting which separator appears last.
    """
    from pricewatch.core.currency import normalize_currency

    if raw is None:
        return None, normalize_currency(currency_hint)
    if isinstance(raw, int | float):
        return (float(raw) if raw >= 0 else None), normalize_currency(currency_hint)

    text = raw.strip()
    if not text:
        return None, normalize_currency(currency_hint)

    parsed = Price.fromstring(text)
    amount = float(parsed.amount) if parsed.amount is not None else None
    currency = parsed.currency or currency_hint

    if amount is None:
        # price_parser gives up on some European groupings; do it manually.
        cleaned = re.sub(r"[^\d.,]", "", text)
        if cleaned:
            if "," in cleaned and "." in cleaned:
                if cleaned.rfind(",") > cleaned.rfind("."):
                    cleaned = cleaned.replace(".", "").replace(",", ".")
                else:
                    cleaned = cleaned.replace(",", "")
            elif "," in cleaned:
                # A single comma with exactly two trailing digits is a decimal
                # separator; otherwise it groups thousands.
                cleaned = (
                    cleaned.replace(",", ".")
                    if re.search(r",\d{1,2}$", cleaned)
                    else cleaned.replace(",", "")
                )
            try:
                amount = float(cleaned)
            except ValueError:
                amount = None

    if amount is not None and amount < 0:
        amount = None
    return (round(amount, 2) if amount is not None else None), normalize_currency(currency)


def absolute_url(base: str, href: str | None) -> str | None:
    if not href:
        return None
    href = href.strip()
    if href.startswith(("javascript:", "mailto:", "#")):
        return None
    return urljoin(base, href)


def canonical_url(url: str) -> str:
    """Strip tracking params and fragments so the same page is one cache key
    and one `external_id`."""
    parts = urlparse(url)
    if parts.query:
        kept = [
            kv
            for kv in parts.query.split("&")
            if kv and kv.split("=")[0].lower() not in _TRACKING_PARAMS
        ]
        query = "&".join(kept)
    else:
        query = ""
    return urlunparse((parts.scheme, parts.netloc, parts.path.rstrip("/") or "/", "", query, ""))


def id_from_url(url: str, pattern: str | None = None) -> str:
    """Stable external id: a regex capture if given, else the last path segment."""
    if pattern:
        match = re.search(pattern, url)
        if match:
            return match.group(1) if match.groups() else match.group(0)
    path = urlparse(url).path.rstrip("/")
    segment = path.rsplit("/", 1)[-1] if path else url
    segment = re.sub(r"\.(html?|php|aspx?)$", "", segment)
    return segment or canonical_url(url)


# --------------------------------------------------------------------------
# Structured data
# --------------------------------------------------------------------------
def iter_jsonld(tree: HTMLParser):
    for node in tree.css('script[type="application/ld+json"]'):
        payload = node.text(deep=True).strip()
        if not payload:
            continue
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            # Some sites emit several concatenated objects or trailing commas.
            try:
                data = json.loads(re.sub(r",\s*([}\]])", r"\1", payload))
            except json.JSONDecodeError:
                continue
        yield from _flatten_jsonld(data)


def _flatten_jsonld(data: Any):
    if isinstance(data, list):
        for item in data:
            yield from _flatten_jsonld(item)
    elif isinstance(data, dict):
        if "@graph" in data:
            yield from _flatten_jsonld(data["@graph"])
        yield data


def _jsonld_type(node: dict) -> set[str]:
    raw = node.get("@type", "")
    if isinstance(raw, list):
        return {str(t).lower() for t in raw}
    return {str(raw).lower()}


def extract_jsonld_product(tree: HTMLParser) -> dict[str, Any] | None:
    """Pull a schema.org Product/Offer into a flat dict.

    Returns keys: title, price, currency, image, sku, brand, availability,
    description, condition.
    """
    for node in iter_jsonld(tree):
        types = _jsonld_type(node)
        if not types & {"product", "individualproduct", "productmodel", "offer", "vehicle"}:
            continue

        offer = node.get("offers") or {}
        if isinstance(offer, list):
            offer = offer[0] if offer else {}
        if not isinstance(offer, dict):
            offer = {}
        if "offer" in types:
            offer = node

        brand = node.get("brand")
        if isinstance(brand, dict):
            brand = brand.get("name")

        image = node.get("image")
        if isinstance(image, list):
            image = image[0] if image else None
        if isinstance(image, dict):
            image = image.get("url")

        availability = str(offer.get("availability") or "").lower()
        condition = str(offer.get("itemCondition") or node.get("itemCondition") or "").lower()

        price_raw = offer.get("price") or offer.get("lowPrice") or offer.get("highPrice")
        if price_raw is None and isinstance(offer.get("priceSpecification"), dict):
            price_raw = offer["priceSpecification"].get("price")

        title = node.get("name")
        if not title:
            continue

        return {
            "title": str(title),
            "price": price_raw,
            "currency": offer.get("priceCurrency") or "",
            "image": image,
            "sku": node.get("sku") or node.get("mpn") or node.get("productID"),
            "brand": brand,
            "description": node.get("description"),
            "availability": availability,
            "condition": condition,
            "url": offer.get("url") or node.get("url"),
        }
    return None


def jsonld_in_stock(availability: str) -> bool:
    """schema.org availability -> bool. Unknown values are treated as in stock
    because most sites simply omit the field when an item is purchasable."""
    negative = ("outofstock", "soldout", "discontinued", "backorder", "preorder")
    return not any(term in availability.replace("_", "") for term in negative)


def extract_next_data(tree: HTMLParser) -> dict[str, Any] | None:
    """Next.js hydration payload - a complete, selector-proof data source on the
    many BG sites built with it."""
    node = tree.css_first("script#__NEXT_DATA__")
    if node is None:
        return None
    try:
        return json.loads(node.text(deep=True))
    except json.JSONDecodeError:
        return None


def extract_meta(tree: HTMLParser) -> dict[str, str]:
    """OpenGraph and twitter card tags - a decent last-resort for title/image."""
    out: dict[str, str] = {}
    for node in tree.css("meta"):
        attrs = node.attributes
        key = attrs.get("property") or attrs.get("name")
        content = attrs.get("content")
        if key and content:
            out[key.lower()] = content.strip()
    return out


def find_in_json(data: Any, keys: tuple[str, ...], max_depth: int = 12) -> Any:
    """Depth-first search for the first value under any of `keys`. Lets adapters
    survive minor restructurings of a site's JSON blob."""
    if max_depth <= 0:
        return None
    if isinstance(data, dict):
        for key in keys:
            if key in data and data[key] not in (None, "", [], {}):
                return data[key]
        for value in data.values():
            found = find_in_json(value, keys, max_depth - 1)
            if found is not None:
                return found
    elif isinstance(data, list):
        for item in data:
            found = find_in_json(item, keys, max_depth - 1)
            if found is not None:
                return found
    return None


def clean_text(raw: str | None, limit: int | None = None) -> str | None:
    if not raw:
        return None
    out = _WS.sub(" ", re.sub(r"<[^>]+>", " ", raw)).strip()
    if limit:
        out = out[:limit]
    return out or None


def to_int(raw: Any) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, int | float):
        return int(raw)
    match = re.search(r"-?\d+", str(raw).replace(" ", ""))
    return int(match.group()) if match else None


def to_float(raw: Any) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, int | float):
        return float(raw)
    match = re.search(r"-?\d+(?:[.,]\d+)?", str(raw).replace(" ", ""))
    return float(match.group().replace(",", ".")) if match else None
