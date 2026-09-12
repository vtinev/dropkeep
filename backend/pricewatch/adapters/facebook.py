"""Facebook Marketplace adapters for goods and property.

Facebook serves both categories from the same application, but PriceWatch keeps
them as separate sources because product searches and property watches have
different persistence and filtering rules.  The two adapters intentionally
share all parsing code.

Marketplace is login/anti-bot protected.  These sources are therefore opt-in
and start disabled.  A user may provide the Cookie header copied from their own
Facebook browser session with ``PW_FACEBOOK_COOKIE``.  The cookie is read from
the environment only and is never copied into the sources table.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Iterator
from typing import Any
from urllib.parse import quote, urlencode

from loguru import logger

from pricewatch.adapters import _bg_realestate as bg
from pricewatch.adapters.base import BaseAdapter, SourceSpec
from pricewatch.config import settings
from pricewatch.core.enums import Condition, FetchTier, ListingKind, SourceKind
from pricewatch.core.schemas import Filters, RawItem
from pricewatch.scraping import parse as P
from pricewatch.scraping.fetcher import default_headers

BASE = "https://www.facebook.com"
ITEM_RE = re.compile(r"/marketplace/item/(\d+)")

# Facebook accepts a readable location slug in Marketplace URLs.  Keep the
# Bulgarian regional capitals deterministic rather than relying on a lossy
# Cyrillic transliteration.
CITY_SLUGS = {
    "благоевград": "blagoevgrad", "бургас": "burgas", "варна": "varna",
    "велико търново": "veliko-tarnovo", "видин": "vidin", "враца": "vratsa",
    "габрово": "gabrovo", "добрич": "dobrich", "кърджали": "kardzhali",
    "кюстендил": "kyustendil", "ловеч": "lovech", "монтана": "montana",
    "пазарджик": "pazardzhik", "перник": "pernik", "плевен": "pleven",
    "пловдив": "plovdiv", "разград": "razgrad", "русе": "ruse",
    "силистра": "silistra", "сливен": "sliven", "смолян": "smolyan",
    "софия": "sofia", "стара загора": "stara-zagora", "търговище": "targovishte",
    "хасково": "haskovo", "шумен": "shumen", "ямбол": "yambol",
}


def _walk(value: Any) -> Iterator[dict[str, Any]]:
    """Yield every mapping in one of Facebook's nested Relay payloads."""
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _json_payloads(html: str) -> Iterator[Any]:
    """Decode Facebook's JSON script payloads (stable across CSS redesigns)."""
    tree = P.parse_html(html)
    for script in tree.css("script[type='application/json']"):
        raw = script.text(deep=True).strip()
        if not raw:
            continue
        try:
            yield json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            continue


def _dig(value: Any, *paths: str) -> Any:
    for path in paths:
        current = value
        for key in path.split("."):
            if not isinstance(current, dict) or key not in current:
                current = None
                break
            current = current[key]
        if current not in (None, "", [], {}):
            return current
    return None


def _text(value: Any) -> str | None:
    if isinstance(value, str):
        return P.clean_text(value)
    if isinstance(value, dict):
        candidate = _dig(value, "text", "name", "formatted_amount", "label")
        return P.clean_text(str(candidate)) if candidate is not None else None
    return P.clean_text(str(value)) if value is not None else None


def _listing_nodes(html: str) -> Iterator[dict[str, Any]]:
    """Find listing entities without depending on their Relay wrapper name."""
    seen: set[str] = set()
    for payload in _json_payloads(html):
        for node in _walk(payload):
            title = _dig(node, "marketplace_listing_title", "listing_title", "title")
            listing_id = _dig(node, "id", "listing_id", "marketplace_listing_id")
            url = _dig(node, "story_url", "url", "listing_url")
            url_id = ITEM_RE.search(str(url or ""))
            if url_id:
                listing_id = url_id.group(1)
            # Ordinary Relay nodes also have id/title, so require a Marketplace
            # signal in either the key set or URL.
            marketplace_signal = (
                "marketplace_listing_title" in node
                or "listing_price" in node
                or "primary_listing_photo" in node
                or url_id is not None
            )
            if not marketplace_signal or not listing_id or not title:
                continue
            key = str(listing_id)
            if key in seen:
                continue
            seen.add(key)
            yield node


def _images(node: dict[str, Any]) -> list[str]:
    found: list[str] = []
    candidates = [
        _dig(node, "primary_listing_photo.image.uri", "primary_listing_photo.image.url"),
        _dig(node, "image.uri", "image.url", "photo_image.uri"),
    ]
    photos = _dig(node, "listing_photos", "photos") or []
    if isinstance(photos, dict):
        photos = photos.get("edges") or photos.get("nodes") or []
    for photo in photos if isinstance(photos, list) else []:
        if isinstance(photo, dict):
            photo = photo.get("node", photo)
            candidates.append(_dig(photo, "image.uri", "image.url", "uri", "url"))
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.startswith("http") and candidate not in found:
            found.append(candidate)
    return found


def _location(node: dict[str, Any]) -> str | None:
    value = _dig(
        node,
        "location_text",
        "location.reverse_geocode.detailed_name",
        "location.reverse_geocode.city",
        "marketplace_listing_seller.location_text",
        "seller_location",
    )
    return _text(value)


def _price(node: dict[str, Any]) -> tuple[float | None, str]:
    block = _dig(node, "listing_price", "price", "formatted_price")
    currency = _dig(node, "listing_price.currency", "price.currency", "currency")
    if isinstance(block, dict):
        raw = _dig(block, "formatted_amount", "text", "amount", "value")
    else:
        raw = block
    return P.parse_price(raw, _text(currency) or "EUR")


def _item_from_node(node: dict[str, Any], *, real_estate: bool) -> RawItem | None:
    listing_id = _dig(node, "id", "listing_id", "marketplace_listing_id")
    url = _text(_dig(node, "story_url", "url", "listing_url"))
    match = ITEM_RE.search(url or "")
    if match:
        listing_id = match.group(1)
    if not listing_id:
        return None
    url = P.canonical_url(P.absolute_url(BASE, url) or f"{BASE}/marketplace/item/{listing_id}/")
    title = _text(_dig(node, "marketplace_listing_title", "listing_title", "title"))
    if not title:
        return None

    description = _text(_dig(node, "redacted_description.text", "description.text", "description"))
    price, currency = _price(node)
    images = _images(node)
    location = _location(node)
    seller = _text(_dig(node, "marketplace_listing_seller.name", "seller.name", "seller_name"))

    combined = " ".join(filter(None, [title, description]))
    city, district = bg.split_location(location, city_first=True)
    area = bg.area_m2(combined)
    rooms = bg.rooms_from_digit(combined) or bg.rooms_from_word(combined)
    property_type = bg.canonical_property_type(combined)

    return RawItem(
        external_id=str(listing_id),
        url=url,
        title=title,
        price=price,
        currency=currency,
        image_url=images[0] if images else None,
        images=images,
        description=description,
        seller=seller,
        condition=Condition.UNKNOWN if real_estate else Condition.USED,
        location=location,
        city=city if real_estate else None,
        district=district if real_estate else None,
        property_type=property_type if real_estate else None,
        area_m2=area if real_estate else None,
        rooms=rooms if real_estate else None,
        attrs={"facebook_category": _text(_dig(node, "marketplace_listing_category_name", "category_name"))},
    )


def parse_marketplace_html(html: str, *, real_estate: bool = False) -> list[RawItem]:
    """Parse search or detail HTML.  Exposed separately for fixture tests."""
    items: list[RawItem] = []
    seen: set[str] = set()
    for node in _listing_nodes(html):
        item = _item_from_node(node, real_estate=real_estate)
        if item and item.external_id not in seen:
            seen.add(item.external_id)
            items.append(item)

    # Small fallback for server-rendered/public result cards.  It deliberately
    # runs only when structured Relay data yielded nothing.
    if items:
        return items
    tree = P.parse_html(html)
    for anchor in tree.css("a[href*='/marketplace/item/']"):
        href = anchor.attributes.get("href", "")
        match = ITEM_RE.search(href)
        if not match or match.group(1) in seen:
            continue
        card = anchor
        for _ in range(3):
            if card.parent is not None:
                card = card.parent
        title = P.text_of(anchor)
        blob = P.text_of(card)
        price, currency = P.parse_price(blob, "EUR")
        image = P.select_attr(card, "img", "src")
        if not title:
            continue
        seen.add(match.group(1))
        items.append(
            RawItem(
                external_id=match.group(1),
                url=P.canonical_url(P.absolute_url(BASE, href) or href),
                title=title,
                price=price,
                currency=currency,
                image_url=image,
                images=[image] if image else [],
                condition=Condition.UNKNOWN if real_estate else Condition.USED,
            )
        )
    return items


class _FacebookBase(BaseAdapter):
    real_estate = False

    def _headers(self) -> dict[str, str]:
        headers = default_headers(referer=BASE)
        if settings.facebook_cookie:
            headers["Cookie"] = settings.facebook_cookie
        return headers

    @staticmethod
    def _browser_cookies() -> list[dict[str, Any]]:
        """Translate a Cookie request header to Playwright/Camoufox cookies."""
        cookies: list[dict[str, Any]] = []
        for part in settings.facebook_cookie.split(";"):
            name, separator, value = part.strip().partition("=")
            if separator and name:
                cookies.append(
                    {"name": name, "value": value, "domain": ".facebook.com", "path": "/"}
                )
        return cookies

    @staticmethod
    def _location_slug(city: str | None) -> str:
        if not city:
            return "bulgaria"
        value = re.sub(r"^(град|гр\.)\s+", "", city.strip().lower())
        return CITY_SLUGS.get(value, quote(value.replace(" ", "-"), safe="-"))

    def _search_url(self, query: str, filters: Filters) -> str:
        location = self._location_slug(filters.city)
        category = ""
        if self.real_estate:
            text = f"{filters.property_type or ''} {query}".lower()
            category = "propertyrentals/" if any(x in text for x in ("rent", "rental", "наем")) else "propertyforsale/"
        path = f"{BASE}/marketplace/{location}/{category}"
        params: dict[str, str | int] = {"query": query}
        if filters.min_price_eur is not None:
            params["minPrice"] = int(filters.min_price_eur)
        if filters.max_price_eur is not None:
            params["maxPrice"] = int(filters.max_price_eur)
        return f"{path}?{urlencode(params)}"

    def _matches_filters(self, item: RawItem, filters: Filters) -> bool:
        from pricewatch.core.currency import to_eur

        price_eur = to_eur(item.price, item.currency)
        if filters.min_price_eur is not None and (
            price_eur is None or price_eur < filters.min_price_eur
        ):
            return False
        if filters.max_price_eur is not None and (
            price_eur is None or price_eur > filters.max_price_eur
        ):
            return False
        if filters.condition and item.condition not in (filters.condition, Condition.UNKNOWN):
            return False
        if not self.real_estate:
            return True
        if filters.min_area_m2 is not None and (
            item.area_m2 is None or item.area_m2 < filters.min_area_m2
        ):
            return False
        if filters.max_area_m2 is not None and (
            item.area_m2 is None or item.area_m2 > filters.max_area_m2
        ):
            return False
        if filters.min_rooms is not None and (item.rooms is None or item.rooms < filters.min_rooms):
            return False
        if filters.max_rooms is not None and (item.rooms is None or item.rooms > filters.max_rooms):
            return False
        if filters.districts and not any(
            district.lower() in (item.district or item.location or "").lower()
            for district in filters.districts
        ):
            return False
        if filters.property_type and item.property_type:
            expected = bg.canonical_property_type(filters.property_type) or filters.property_type.lower()
            if item.property_type != expected:
                return False
        return True

    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        url = self._search_url(query or "", filters)
        result = await self.fetch(
            url,
            headers=self._headers(),
            cookies=self._browser_cookies(),
            wait_selector="a[href*='/marketplace/item/']",
        )
        if not result.ok:
            if result.blocked:
                logger.warning("{}: Facebook blocked the Marketplace request", self.slug)
            return
        items = parse_marketplace_html(result.text, real_estate=self.real_estate)
        if not items:
            self.degraded = True
            logger.warning("{}: no Marketplace listing data found (session may have expired)", self.slug)
            return
        count = 0
        for item in items:
            if not self._matches_filters(item, filters):
                continue
            yield item
            count += 1
            if count >= filters.limit:
                return

    async def crawl(self, query: str | None, filters: Filters) -> AsyncIterator[RawItem]:
        async for item in self.search(query or filters.property_type or "", filters):
            yield item

    async def fetch_item(self, url: str) -> RawItem | None:
        result = await self.fetch(
            url, ttl=0, headers=self._headers(), cookies=self._browser_cookies()
        )
        if not result.ok:
            return None
        wanted = ITEM_RE.search(url)
        items = parse_marketplace_html(result.text, real_estate=self.real_estate)
        if wanted:
            return next((item for item in items if item.external_id == wanted.group(1)), None)
        return items[0] if items else None


class FacebookMarketplaceAdapter(_FacebookBase):
    spec = SourceSpec(
        slug="facebook_marketplace",
        name="Facebook Marketplace",
        kind=SourceKind.MARKETPLACE,
        base_url=f"{BASE}/marketplace",
        # Logged-in HTML often contains the full Relay payload.  Start with
        # curl_cffi and let the shared fetcher escalate through browser tiers
        # only when Facebook challenges the request.
        default_tier=FetchTier.HTTP,
        rate_limit_rps=0.1,
        schedule_minutes=180,
        cache_ttl_seconds=1800,
        opt_in=True,
        notes="Opt-in: set PW_FACEBOOK_COOKIE from your own session; scraping may trigger Facebook account checks.",
    )
    listing_kind = ListingKind.SECONDHAND


class FacebookRealEstateAdapter(_FacebookBase):
    real_estate = True
    spec = SourceSpec(
        slug="facebook_real_estate",
        name="Facebook Marketplace Property",
        kind=SourceKind.REAL_ESTATE,
        base_url=f"{BASE}/marketplace",
        default_tier=FetchTier.HTTP,
        rate_limit_rps=0.1,
        schedule_minutes=180,
        cache_ttl_seconds=1800,
        opt_in=True,
        notes="Opt-in property source: set PW_FACEBOOK_COOKIE from your own Facebook session.",
    )
    listing_kind = ListingKind.REAL_ESTATE
