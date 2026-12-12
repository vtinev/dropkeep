"""Facebook Marketplace adapters for goods and property.

Facebook serves both categories from the same application, but Dropkeep keeps
them as separate sources because product searches and property watches have
different persistence and filtering rules.  The two adapters intentionally
share all parsing code.

Marketplace is login/anti-bot protected.  These sources are therefore opt-in
and start disabled.  A user may provide the Cookie header copied from their own
Facebook browser session as the sources' ``cookie`` setting (shared by both
Facebook sources; ``PW_FACEBOOK_COOKIE`` remains a fallback). It is stored
write-only in the settings table and never copied into the sources table.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Iterator
from typing import Any
from urllib.parse import quote, urlencode

from loguru import logger

from dropkeep.adapters import _bg_realestate as bg
from dropkeep.adapters.base import BaseAdapter, SourceSpec
from dropkeep.core.enums import Condition, FetchTier, ListingKind, SourceKind
from dropkeep.core.places import area_key
from dropkeep.core.property_locations import matches_location, settlements
from dropkeep.core.schemas import Filters, RawItem
from dropkeep.core.text import transliterate
from dropkeep.packs.schema import SettingField
from dropkeep.scraping import parse as P
from dropkeep.scraping.fetcher import default_headers

BASE = "https://www.facebook.com"
ITEM_RE = re.compile(r"/marketplace/item/(\d+)")

# Facebook accepts a readable location slug in Marketplace URLs: the city in
# Bulgarian streamlined transliteration, except Sofia.
CITY_SLUGS = bg.city_slugs({"софия": "sofia"})
_LATIN_CITIES = set(CITY_SLUGS.values())
_CYRILLIC = re.compile(r"[а-яА-Я]")

# Logged out, the propertyforsale category ignores the city and shows random
# San Francisco items, so sales go through plain search with a Bulgarian word.
PROPERTY_WORDS = {
    "apartment": "апартамент",
    "studio": "гарсониера",
    "maisonette": "мезонет",
    "house": "къща",
    "house_floor": "етаж от къща",
    "villa": "вила",
    "plot": "парцел",
    "land": "земя",
    "office": "офис",
    "shop": "магазин",
    "warehouse": "склад",
    "garage": "гараж",
    "hotel": "хотел",
    "restaurant": "ресторант",
    "industrial": "промишлен имот",
}
_RENT_RE = re.compile(r"под\s+наем|наем\b|\bfor\s+rent\b|\brental\b", re.IGNORECASE)


def in_bulgaria(location: str | None) -> bool:
    """Facebook names Bulgarian places in Cyrillic; anything else is a fallback
    to some other region (logged out, that is the San Francisco Bay Area)."""
    if not location:
        return True
    if _CYRILLIC.search(location):
        return True
    head = location.split(",")[0].strip().lower().replace(" ", "-")
    return head in _LATIN_CITIES or "bulgaria" in location.lower()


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
        attrs={
            "facebook_category": _text(
                _dig(node, "marketplace_listing_category_name", "category_name")
            )
        },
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


FACEBOOK_SETTINGS = [
    SettingField(
        id="cookie",
        label="Facebook cookie",
        type="secret",
        required=True,
        placeholder="c_user=…; xs=…",
        hint="The Cookie header from your own logged-in browser. Logged out, Facebook shows "
        "another country's listings. Shared by both Facebook sources.",
    ),
    SettingField(
        id="cities",
        label="Cities to search",
        default="sofia,plovdiv,varna,burgas",
        hint="Comma-separated Marketplace locations, used when a search names no city.",
    ),
]


class _FacebookBase(BaseAdapter):
    real_estate = False

    def _headers(self) -> dict[str, str]:
        headers = default_headers(referer=BASE)
        if cookie := self.setting("cookie"):
            headers["Cookie"] = cookie
        return headers

    def _browser_cookies(self) -> list[dict[str, Any]]:
        """Translate a Cookie request header to Playwright/Camoufox cookies."""
        cookies: list[dict[str, Any]] = []
        for part in self.setting("cookie").split(";"):
            name, separator, value = part.strip().partition("=")
            if separator and name:
                cookies.append(
                    {"name": name, "value": value, "domain": ".facebook.com", "path": "/"}
                )
        return cookies

    @staticmethod
    def _location_slug(city: str) -> str:
        value = re.sub(r"^(град|гр\.|с\.)\s*", "", city.strip().lower())
        if value in CITY_SLUGS:
            return CITY_SLUGS[value]
        return quote(re.sub(r"[\s_]+", "-", transliterate(value)), safe="-")

    def _locations(self, filters: Filters) -> list[str]:
        cls = type(self)
        if cls.real_estate and filters.region:
            return [cls._location_slug(filters.region)]
        if filters.city and (not cls.real_estate or area_key(filters.city) in CITY_SLUGS):
            return [cls._location_slug(filters.city)]
        cities = [c.strip() for c in self.setting("cities").split(",") if c.strip()]
        return [cls._location_slug(c) for c in cities] or ["sofia"]

    def search_urls(self, query: str, filters: Filters) -> list[str]:
        return [self._search_url(query, filters, location) for location in self._locations(filters)]

    def _search_url(self, query: str, filters: Filters, location: str | None = None) -> str:
        location = location or self._locations(filters)[0]
        category = "search/" if query else ""
        if self.real_estate:
            if self._wants_rent(query, filters):
                category = "propertyrentals/"
            else:
                category = "search/"
                query = self._property_query(query, filters)
                if (
                    filters.city
                    and area_key(filters.city) not in CITY_SLUGS
                    and filters.city.casefold() not in query.casefold()
                ):
                    query = f"{query} {filters.city}"
        path = f"{BASE}/marketplace/{location}/{category}"
        params: dict[str, str | int] = {"query": query}
        if query and not self.real_estate:
            params["exact"] = "false"
        if filters.min_price_eur is not None:
            params["minPrice"] = int(filters.min_price_eur)
        if filters.max_price_eur is not None:
            params["maxPrice"] = int(filters.max_price_eur)
        return f"{path}?{urlencode(params)}"

    @staticmethod
    def _wants_rent(query: str, filters: Filters) -> bool:
        text = f"{filters.property_type or ''} {query}".lower()
        return any(x in text for x in ("rent", "rental", "наем"))

    @staticmethod
    def _property_query(query: str, filters: Filters) -> str:
        """Bulgarian search words: an English type name finds nothing here."""
        query = query.strip()
        if query and query.lower() not in PROPERTY_WORDS:
            return query
        kind = (query or filters.property_type or "").lower()
        return PROPERTY_WORDS.get(kind, "имот")

    def _matches_filters(self, item: RawItem, filters: Filters) -> bool:
        city_matches = (
            self.real_estate and filters.city and matches_location(item, None, filters.city)
        )
        if not in_bulgaria(item.location) and not city_matches and not item.attrs.get("region"):
            return False
        if self.real_estate and filters.city and not city_matches:
            return False
        if filters.condition and item.condition not in (filters.condition, Condition.UNKNOWN):
            return False
        if self.real_estate and filters.property_type and item.property_type:
            expected = (
                bg.canonical_property_type(filters.property_type) or filters.property_type.lower()
            )
            if item.property_type != expected:
                return False
        # Goods carry no area, rooms or neighbourhood, so only the price bounds apply to them.
        return bg.within_filters(item, filters)

    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        seen: set[str] = set()
        count = 0
        parsed_any = False
        regional_names = set()
        if self.real_estate and filters.region:
            choices = await settlements(filters.region)
            regional_names = {transliterate(area_key(item["value"])) for item in choices}
            regional_names.add(transliterate(area_key(filters.region)))
        # Plain search mixes rentals into property sales.
        sales_only = self.real_estate and not self._wants_rent(query or "", filters)
        for url in self.search_urls(query or "", filters):
            result = await self.fetch(
                url,
                headers=self._headers(),
                cookies=self._browser_cookies(),
                wait_selector="a[href*='/marketplace/item/']",
            )
            if not result.ok:
                if result.blocked:
                    logger.warning("{}: Facebook blocked the Marketplace request", self.slug)
                continue
            items = parse_marketplace_html(result.text, real_estate=self.real_estate)
            if not items:
                logger.warning("{}: no Marketplace listing data found at {}", self.slug, url)
                continue
            parsed_any = True
            if not any(in_bulgaria(item.location) for item in items):
                logger.warning("{}: Facebook ignored the location in {}", self.slug, url)
            for item in items:
                if regional_names and transliterate(area_key(item.city)) in regional_names:
                    item.attrs["region"] = filters.region
                if self.real_estate and filters.city and matches_location(item, None, filters.city):
                    item.city = filters.city
                if item.external_id in seen or not self._matches_filters(item, filters):
                    continue
                if sales_only and _RENT_RE.search(f"{item.title} {item.description or ''}"):
                    continue
                seen.add(item.external_id)
                yield item
                count += 1
                if count >= filters.limit:
                    return

        if not parsed_any:
            self.degraded = True
            raise RuntimeError(
                "Facebook returned no Marketplace listing data. Its public search may require a signed-in Facebook session; retry or connect a session."
            )

    async def crawl(self, query: str | None, filters: Filters) -> AsyncIterator[RawItem]:
        async for item in self.search(query or "", filters):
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
        country="BG",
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
        settings=FACEBOOK_SETTINGS,
        settings_group="facebook",
        notes="Opt-in: set the cookie from your own session; scraping may trigger Facebook account checks.",
    )
    listing_kind = ListingKind.SECONDHAND


class FacebookRealEstateAdapter(_FacebookBase):
    real_estate = True
    spec = SourceSpec(
        country="BG",
        slug="facebook_real_estate",
        name="Facebook Marketplace Property",
        kind=SourceKind.REAL_ESTATE,
        base_url=f"{BASE}/marketplace",
        default_tier=FetchTier.HTTP,
        rate_limit_rps=0.1,
        schedule_minutes=180,
        cache_ttl_seconds=1800,
        opt_in=True,
        settings=FACEBOOK_SETTINGS,
        settings_group="facebook",
        notes="Opt-in property source: set the cookie from your own Facebook session.",
    )
    listing_kind = ListingKind.REAL_ESTATE
