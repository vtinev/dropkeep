"""Imoti.net real-estate adapter.

Imoti.net is server-rendered and answers plain HTTP (curl_cffi, Chrome
fingerprint) with full listing pages - no JS challenge - so this adapter uses
the HTTP tier and pins it per request: an existing `sources` row may still
carry the old ``browser`` tier, and the fetcher never steps *down* a tier.

URL scheme (reverse-engineered from the site's own search form, which POSTs
to ``/bg/obiavi/r`` and 302-redirects to these crawlable paths):

    https://www.imoti.net/bg/obiavi/r/prodava/<city>[/<type>][/?page=<n>]

    city   oblast-capital slug from CITY_SLUGS ("София" -> "sofia",
           "Велико Търново" -> "tarnovo", "Кюстендил" -> "kustendil").
           An unknown slug is a 404, so unsupported cities raise ValueError.
    type   one property-type slug (TYPE_SLUGS / ROOMS_TO_SLUG). An *unknown*
           slug is silently ignored by the site (it serves the unfiltered
           feed), so only slugs confirmed via the form redirect are listed.
    page   ``?page=N``, 30 cards per page; an empty ``ul.real-estates`` means
           no (more) results, a page past the end returns 403.

Price ranges and multi-type searches ("apartment" = 1..5-room flats) cannot be
expressed in the path. For those the adapter POSTs the same form the site
uses (``world_area_id``, ``property_type_id[]``, ``price-range-from/to``);
the response embeds a server-side search id, whose further pages are plain
GETs of ``/bg/obiavi/r/<sid>?page=N`` (no cookies needed). If the POST fails
the adapter falls back to the path URL. Price, area, rooms, district and type
are always re-checked client-side as well.

Search pages carry an ld+json ItemList, but it holds only URLs; the card
markup (``ul.real-estates > li``) has the actual data. Detail pages carry a
full ``RealEstateListing`` ld+json, which `fetch_item` prefers.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from urllib.parse import urlparse

from loguru import logger
from selectolax.lexbor import LexborHTMLParser as HTMLParser
from selectolax.lexbor import LexborNode as Node

from pricewatch.adapters import _bg_realestate as bg
from pricewatch.adapters.base import BaseAdapter, SourceSpec
from pricewatch.core.enums import Condition, FetchTier, ListingKind, SourceKind
from pricewatch.core.schemas import Filters, RawItem
from pricewatch.scraping import parse as P
from pricewatch.scraping.fetcher import FetchResult

BASE = "https://www.imoti.net"
PAGE_SIZE = 30

# Slugs exactly as the site's own city links use them (see module docstring).
CITY_SLUGS = bg.city_slugs(
    {"софия": "sofia", "велико търново": "tarnovo", "кюстендил": "kustendil"}
)

# Canonical property type (bg.PROPERTY_TYPES) -> confirmed site slug.
# "apartment" deliberately absent: see module docstring.
TYPE_SLUGS: dict[str, str] = {
    "studio": "atelie-tavan",
    "maisonette": "mezonet",
    "house": "kashta",
    "house_floor": "etaj-ot-kashta",
    "villa": "vila",
    "plot": "parcel",
    "land": "zemedelski-imot",
    "office": "ofis",
    "shop": "magazin",
    "warehouse": "sklad",
    "garage": "garaj",
    "hotel": "hotel",
    "restaurant": "zavedenie",
    "industrial": "promishlen-imot",
}
ROOMS_TO_SLUG = {1: "ednostaen", 2: "dvustaen", 3: "tristaen", 4: "chetiristaen", 5: "mnogostaen"}

# Listing URLs embed the type slug (/bg/obiava/prodava/<city>/<district>/<type>/<id>),
# which is a more reliable type signal than the Bulgarian title.
SLUG_TO_TYPE: dict[str, str] = {
    **{slug: "apartment" for slug in ROOMS_TO_SLUG.values()},
    **{slug: kind for kind, slug in TYPE_SLUGS.items()},
    "tyrgovski-obekt": "shop",
}
SLUG_TO_ROOMS = {slug: rooms for rooms, slug in ROOMS_TO_SLUG.items()}

# Ids used by the POST search form (``world_area_id`` / ``property_type_id[]``
# <select> options on every results page) - needed only for the sid search.
REGION_AREA_IDS = {
    "София": 60,
    "Пловдив": 38,
    "Варна": 7,
    "Бургас": 12,
    "Благоевград": 10,
    "Велико Търново": 15,
    "Видин": 17,
    "Враца": 19,
    "Габрово": 22,
    "Добрич": 24,
    "Кърджали": 26,
    "Кюстендил": 28,
    "Ловеч": 30,
    "Монтана": 32,
    "Пазарджик": 33,
    "Перник": 35,
    "Плевен": 37,
    "Разград": 41,
    "Русе": 43,
    "Силистра": 45,
    "Сливен": 47,
    "Смолян": 49,
    "Стара Загора": 51,
    "Търговище": 53,
    "Хасково": 55,
    "Шумен": 57,
    "Ямбол": 59,
}
WORLD_AREA_IDS: dict[str, int] = {
    "sofia": 1,
    "plovdiv": 2,
    "varna": 13,
    "burgas": 11,
    "blagoevgrad": 9,
    "tarnovo": 14,
    "vidin": 16,
    "vratsa": 18,
    "gabrovo": 21,
    "dobrich": 23,
    "kardzhali": 25,
    "kustendil": 27,
    "lovech": 29,
    "montana": 31,
    "pazardzhik": 39,
    "pernik": 34,
    "pleven": 36,
    "razgrad": 40,
    "ruse": 42,
    "silistra": 44,
    "sliven": 46,
    "smolyan": 48,
    "stara-zagora": 50,
    "targovishte": 52,
    "haskovo": 54,
    "shumen": 56,
    "yambol": 58,
}
SLUG_TO_FORM_IDS: dict[str | None, tuple[int, ...]] = {
    None: (),
    "ednostaen": (5,),
    "dvustaen": (6,),
    "tristaen": (9,),
    "chetiristaen": (27,),
    "mnogostaen": (10,),
    "mezonet": (8,),
    "atelie-tavan": (13,),
    "ofis": (11,),
    "garaj": (20,),
    "kashta": (14,),
    "etaj-ot-kashta": (15,),
    "vila": (25,),
    "parcel": (16,),
    "magazin": (17,),
    "zavedenie": (18,),
    "promishlen-imot": (23,),
    "hotel": (21,),
    "sklad": (19,),
    "zemedelski-imot": (24,),
}
APARTMENT_FORM_IDS = (5, 6, 9, 27, 10)
SEARCH_URL = f"{BASE}/bg/obiavi/r"
_SID_RE = re.compile(r'id="search_summary_form"[^>]*action="/bg/obiavi/r/([A-Za-z0-9]+)"')

# Unfiltered crawl: the plain city feed is mostly flats, so add explicit
# house and plot slices or those never reach the result cap.
ALL_TYPE_SEGMENTS: tuple[str | None, ...] = (None, "kashta", "parcel")

_ID_RE = re.compile(r"/(\d{4,})/?$")
_PRICE_RE = re.compile(r"(\d[\d\s]*(?:[.,]\d+)?)\s*(€|EUR|BGN|лв)", re.IGNORECASE)
_FLOOR_RE = re.compile(r"Етаж\s*:?\s*(-?\d+|Партер|Сутерен)(?:\s*от\s*(\d+))?", re.IGNORECASE)
_SQM_RE = re.compile(r"\s*\bм\s*(?:2|²)", re.IGNORECASE)


def _clean_url(href: str | None) -> str | None:
    """Absolute listing URL without the per-session ``?sid=&page=`` noise."""
    url = P.absolute_url(BASE, href)
    if not url:
        return None
    parts = urlparse(url)
    return f"{BASE}{parts.path.rstrip('/')}"


def _url_type(url: str) -> tuple[str | None, int | None]:
    """(canonical type, rooms) from the type slug embedded in a listing URL."""
    segments = urlparse(url).path.rstrip("/").split("/")
    slug = segments[-2] if len(segments) >= 2 else ""
    return SLUG_TO_TYPE.get(slug), SLUG_TO_ROOMS.get(slug)


def _area(text: str | None) -> float | None:
    # The site writes "40 м<sup>2</sup>" (Cyrillic м), which the shared helper
    # does not recognise; rewrite it to the "кв.м" idiom it does.
    return bg.area_m2(_SQM_RE.sub(" кв.м", text)) if text else None


def _floor(text: str | None) -> tuple[int | None, int | None]:
    m = _FLOOR_RE.search(text or "")
    if not m:
        return None, None
    raw, total = m.group(1), m.group(2)
    if raw.lstrip("-").isdigit():
        return int(raw), int(total) if total else None
    return bg.floor_and_total(f"{raw} от {total or 0}") if total else (None, None)


def _price(text: str | None) -> tuple[float | None, str]:
    """First amount on the card (EUR is listed first, BGN second)."""
    m = _PRICE_RE.search(text or "")
    if not m:
        return None, "EUR"
    currency = "EUR" if m.group(2) in ("€", "EUR") else "BGN"
    return P.parse_price(m.group(1).replace(" ", ""), currency)


def _description(tree: HTMLParser) -> str | None:
    """The div.text right after the "Описание на имота" heading; the page
    also carries div.text blocks for unrelated "similar listings"."""
    for heading in tree.css("h2"):
        if not P.text_of(heading).startswith("Описание"):
            continue
        sibling = heading.next
        while sibling is not None and sibling.tag in ("-text", "-comment"):
            sibling = sibling.next
        if sibling is not None and sibling.tag == "div":
            return P.text_of(sibling) or None
    return None


def _norm_city(city: str) -> str:
    return re.sub(r"^(град|гр\.)\s+", "", city.strip().lower())


class ImotiNetAdapter(BaseAdapter):
    spec = SourceSpec(
        country="BG",
        slug="imotinet",
        name="Imoti.net",
        kind=SourceKind.REAL_ESTATE,
        base_url=BASE,
        default_tier=FetchTier.HTTP,
        rate_limit_rps=0.2,
        schedule_minutes=240,
        cache_ttl_seconds=3600,
        notes="Server-rendered; plain HTTP works. Path-based city/type URLs, client-side price filter.",
    )
    listing_kind = ListingKind.REAL_ESTATE

    # -- URL building ------------------------------------------------------
    def city_slug(self, city: str | None) -> str:
        if not city:
            return "sofia"
        key = _norm_city(city)
        if key not in CITY_SLUGS:
            raise ValueError(f"imoti.net does not support city {city!r}")
        return CITY_SLUGS[key]

    def _canonical_type(self, property_type: str | None) -> str | None:
        if not property_type:
            return None
        raw = property_type.strip().lower()
        return raw if raw in TYPE_SLUGS or raw == "apartment" else bg.canonical_property_type(raw)

    def segment_for(self, filters: Filters) -> str | None:
        kind = self._canonical_type(filters.property_type)
        if kind in TYPE_SLUGS:
            return TYPE_SLUGS[kind]
        if (
            kind in (None, "apartment")
            and filters.min_rooms
            and filters.min_rooms == filters.max_rooms
        ):
            return ROOMS_TO_SLUG.get(min(filters.min_rooms, 5))
        return None

    def _segments_for_crawl(self, filters: Filters) -> tuple[str | None, ...]:
        if filters.property_type or filters.min_rooms or filters.max_rooms:
            return (self.segment_for(filters),)
        return ALL_TYPE_SEGMENTS

    def list_url(self, city_slug: str, segment: str | None, page: int = 1) -> str:
        url = f"{BASE}/bg/obiavi/r/prodava/{city_slug}/"
        if segment:
            url += f"{segment}/"
        return f"{url}?page={page}" if page > 1 else url

    def _guess_from_query(self, query: str) -> tuple[str | None, str | None]:
        """No keyword search exists on the path scheme, so a free-text query
        is tokenised into (city, canonical type) for the same URL builder."""
        lowered = query.lower()
        city = next((name for name in CITY_SLUGS if name in lowered), None)
        rooms = bg.rooms_from_digit(lowered) or bg.rooms_from_word(lowered)
        kind = bg.canonical_property_type(lowered)
        if kind == "apartment" and rooms:
            return city, f"rooms:{rooms}"
        return city, kind

    # -- parsing -----------------------------------------------------------
    def _item(self, node: Node) -> RawItem | None:
        link = node.css_first("a.box-link") or node.css_first('a[href*="/obiava/"]')
        url = _clean_url(link.attributes.get("href") if link else None)
        if not url or not (m := _ID_RE.search(url)):
            return None
        heading = node.css_first("h3")
        heading_text = re.sub(r"\s+", " ", heading.text(separator=" ")).strip() if heading else ""
        offer_type = P.select_text(node, "h3 .re-offer-type")
        label = heading_text[len(offer_type) :].strip() if offer_type else heading_text
        label = _SQM_RE.sub(" м²", label).strip(" ,")
        location = P.select_text(node, ".location") or None
        city, district = bg.split_location(location)
        price, currency = _price(P.select_text(node, ".price"))
        params = " | ".join(P.text_of(li) for li in node.css("ul.parameters li"))
        floor, total_floors = _floor(params)
        url_type, url_rooms = _url_type(url)
        kind_label = label.split(",")[0]
        image = P.select_attr(node, "figure img", "src") or P.select_attr(
            node, "figure img", "data-src"
        )
        seller = next((P.text_of(s) for s in node.css("p .re-offer-type")), None)
        description = next(
            (
                P.text_of(p)
                for p in node.css(".real-estate-text > p")
                if "публикувана от" not in P.text_of(p)
            ),
            None,
        )
        title = f"{label}, {location}" if location else label
        return RawItem(
            external_id=m.group(1),
            url=url,
            title=title or f"Обява {m.group(1)}",
            price=price,
            currency=currency,
            image_url=P.absolute_url(BASE, image) if image else None,
            description=P.clean_text(description, 2000),
            seller=seller or None,
            condition=Condition.UNKNOWN,
            location=location,
            city=city,
            district=district,
            property_type=url_type or bg.canonical_property_type(kind_label),
            area_m2=_area(heading_text),
            rooms=url_rooms or bg.rooms_from_digit(kind_label) or bg.rooms_from_word(kind_label),
            floor=floor,
            total_floors=total_floors,
            attrs={"raw_params": params} if params else {},
        )

    def parse_search(self, html: str) -> list[RawItem]:
        tree = HTMLParser(html)
        seen: set[str] = set()
        items: list[RawItem] = []
        for node in tree.css("ul.real-estates > li"):
            item = self._item(node)
            if item and item.external_id not in seen:
                seen.add(item.external_id)
                items.append(item)
        return items

    def _matches(self, item: RawItem, filters: Filters, want_type: str | None) -> bool:
        if want_type and item.property_type != want_type:
            return False
        return bg.within_filters(item, filters)

    # -- crawling ----------------------------------------------------------
    def form_data(
        self, city_slug: str, segment: str | None, filters: Filters, want_type: str | None
    ) -> list[tuple[str, str]] | None:
        """POST body for a server-side search, or None when the plain path
        URL already expresses everything. The site only accepts price ranges
        and multi-type ("apartment") searches through this form; it answers
        with a session id (``sid``) whose result pages are plain GETs."""
        has_price = bool(filters.min_price_eur or filters.max_price_eur)
        if not (has_price or want_type == "apartment") or city_slug not in WORLD_AREA_IDS:
            return None
        if want_type not in (None, "apartment") or segment not in SLUG_TO_FORM_IDS:
            return None
        type_ids = APARTMENT_FORM_IDS if want_type == "apartment" else SLUG_TO_FORM_IDS[segment]
        data = [("ad_type_id", "2"), ("world_area_id", str(WORLD_AREA_IDS[city_slug]))]
        data += [("property_type_id[]", str(type_id)) for type_id in type_ids]
        if has_price:
            data += [
                (
                    "price-range-from",
                    str(int(filters.min_price_eur)) if filters.min_price_eur else "",
                ),
                (
                    "price-range-to",
                    str(int(filters.max_price_eur)) if filters.max_price_eur else "",
                ),
                ("price-range-currency", "EUR"),
            ]
        return data

    async def _first_page_via_form(
        self, form: list[tuple[str, str]]
    ) -> tuple[str | None, FetchResult]:
        """POST the search form; return (sid result-page base URL, result)."""
        # No cache (the URL is the same for every search) and no escalation
        # (browser tiers would silently turn the POST into a GET).
        result = await self.fetch(
            SEARCH_URL,
            tier=FetchTier.HTTP,
            method="POST",
            data=form,
            use_cache=False,
            escalate=False,
        )
        m = _SID_RE.search(result.text) if result.ok else None
        if not m:
            logger.info(
                "imotinet: form search unavailable (HTTP {}), using path URLs", result.status
            )
            return None, result
        return f"{SEARCH_URL}/{m.group(1)}", result

    async def _crawl_url(  # noqa: PLR0915 - legacy, see CONTRIBUTING
        self,
        city_slug: str,
        segment: str | None,
        filters: Filters,
        want_type: str | None,
        location: tuple[int, int | None] | None = None,
    ) -> AsyncIterator[RawItem]:
        seen: set[str] = set()
        count = 0
        form = self.form_data(city_slug, segment, filters, want_type)
        if location:
            area_id, settlement_id = location
            form = form or [("ad_type_id", "2")]
            form = [(key, value) for key, value in form if key != "world_area_id"]
            form.append(("world_area_id", str(area_id)))
            if settlement_id:
                form.append(("second_descendant_id[]", str(settlement_id)))
            if not any(key == "property_type_id[]" for key, _ in form):
                type_ids = (
                    APARTMENT_FORM_IDS
                    if want_type == "apartment"
                    else SLUG_TO_FORM_IDS.get(segment, ())
                )
                form.extend(("property_type_id[]", str(type_id)) for type_id in type_ids)
        sid_base: str | None = None
        for page in range(1, max(1, filters.max_pages) + 1):
            result = None
            if page == 1 and form:
                sid_base, posted = await self._first_page_via_form(form)
                if location and not sid_base:
                    raise RuntimeError(
                        "Imoti.net could not apply the selected region and settlement; please retry"
                    )
                result = posted if sid_base else None
            if result is None:
                url = (
                    f"{sid_base}?page={page}"
                    if sid_base
                    else self.list_url(city_slug, segment, page)
                )
                # Pin HTTP: a stale DB row may still say "browser" (module docstring).
                result = await self.fetch(url, tier=FetchTier.HTTP)
            url = result.url
            if not result.ok:
                if page > 1:
                    logger.debug("imotinet: stopping at {} (HTTP {})", url, result.status)
                    break
                if result.blocked:
                    raise RuntimeError(f"imotinet: blocked fetching {url} (HTTP {result.status})")
                self.degraded = True
                logger.warning(
                    "imotinet: first page failed {} (HTTP {}, {})", url, result.status, result.error
                )
                break
            tree = HTMLParser(result.text)
            if tree.css_first("ul.real-estates") is None:
                self.degraded = True
                logger.warning("imotinet: listing container missing on {}", url)
                break
            items = self.parse_search(result.text)
            cards = len(tree.css("ul.real-estates > li"))
            if not items and cards:
                self.degraded = True
                logger.warning("imotinet: cards present but none parsed on {}", url)
                break
            fresh = [item for item in items if item.external_id not in seen]
            for item in fresh:
                seen.add(item.external_id)
                if location and filters.region:
                    item.attrs["region"] = filters.region
                if not self._matches(item, filters, want_type):
                    continue
                yield item
                count += 1
                if count >= filters.limit:
                    return
            if cards < PAGE_SIZE or not fresh:
                break

    def _want_type(self, filters: Filters, segment: str | None) -> str | None:
        """Client-side type check, needed only when the URL can't express it."""
        kind = self._canonical_type(filters.property_type)
        return kind if kind and segment is None else None

    async def _resolve_location(self, filters: Filters) -> tuple[int, int | None] | None:
        from pricewatch.core.places import area_key

        if not filters.region:
            if filters.city and _norm_city(filters.city) not in CITY_SLUGS:
                raise ValueError(
                    "Choose a region for this town or village before searching Imoti.net"
                )
            return None
        if filters.city and area_key(filters.city) == area_key(filters.region):
            return None
        area_id = REGION_AREA_IDS[filters.region]
        if not filters.city:
            return area_id, None
        result = await self.fetch(
            f"{BASE}/bg/application/xhr?method=get_second_descendants_by_wa_id&waid={area_id}",
            tier=FetchTier.HTTP,
            ttl=86400,
        )
        if not result.ok:
            raise RuntimeError("Imoti.net settlement lookup failed; please retry")
        data = result.json()
        candidates = [
            int(key.lstrip("+"))
            for key, value in data.items()
            if isinstance(value, dict) and area_key(value.get("title")) == area_key(filters.city)
        ]
        if len(candidates) != 1:
            raise ValueError(f"Imoti.net could not resolve {filters.city!r} in {filters.region}")
        return area_id, candidates[0]

    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        if filters.region:
            async for item in self.crawl(None, filters):
                yield item
            return
        guessed_city, guessed_kind = self._guess_from_query(query) if query else (None, None)
        city_slug = self.city_slug(filters.city or guessed_city)
        if not filters.property_type and guessed_kind:
            if guessed_kind.startswith("rooms:"):
                rooms = int(guessed_kind.split(":")[1])
                filters = filters.model_copy(update={"min_rooms": rooms, "max_rooms": rooms})
            else:
                filters = filters.model_copy(update={"property_type": guessed_kind})
        segment = self.segment_for(filters)
        async for item in self._crawl_url(
            city_slug, segment, filters, self._want_type(filters, segment)
        ):
            yield item

    async def crawl(self, query: str | None, filters: Filters) -> AsyncIterator[RawItem]:
        if query:
            async for item in self.search(query, filters):
                yield item
            return
        location = await self._resolve_location(filters)
        city_slug = self.city_slug(filters.region if location else filters.city)
        segments = self._segments_for_crawl(filters)
        quota = max(1, (filters.limit + len(segments) - 1) // len(segments))
        sliced = filters.model_copy(update={"limit": quota})
        seen: set[str] = set()
        count = 0
        for segment in segments:
            want = self._want_type(filters, segment)
            async for item in self._crawl_url(city_slug, segment, sliced, want, location):
                if item.external_id in seen:
                    continue
                seen.add(item.external_id)
                yield item
                count += 1
                if count >= filters.limit:
                    return

    # -- single listing ----------------------------------------------------
    def parse_item(self, html: str, url: str) -> RawItem | None:
        tree = HTMLParser(html)
        data = next(
            (
                n
                for n in P.iter_jsonld(tree)
                if "realestatelisting" in str(n.get("@type", "")).lower()
            ),
            {},
        )
        url = _clean_url(data.get("url") or url) or url
        m = _ID_RE.search(url)
        heading = P.select_text(tree, "h2[itemprop=name]")
        title_raw = P.select_text(tree, "h1") or str(data.get("name") or "") or heading
        if not m or not title_raw:
            return None
        title_raw = re.sub(r"\s+,", ",", title_raw)
        location = P.select_text(tree, "header .location") or None
        city, district = bg.split_location(location)

        offers = data.get("offers") if isinstance(data.get("offers"), dict) else {}
        if offers.get("price") is not None:
            price, currency = P.parse_price(
                offers.get("price"), offers.get("priceCurrency") or "EUR"
            )
        else:
            price, currency = _price(P.select_text(tree, ".big-price"))

        floor_size = data.get("floorSize") if isinstance(data.get("floorSize"), dict) else {}
        area = P.to_float(floor_size.get("value")) or _area(heading)
        # Two detail layouts exist: icon tiles (ul.features) and a sidebar table.
        features = " | ".join(
            [P.text_of(li) for li in tree.css("ul.features li")]
            + [
                " ".join(P.text_of(td) for td in tr.css("td"))
                for tr in tree.css(".simple-table tr")
                if tr.css_first("td")
            ]
        )
        floor, total_floors = _floor(features)
        year_m = re.search(r"Година на стр\w*\.?\s*:?\s*(\d{4})", features)

        description = _description(tree) or str(data.get("description") or "")
        images = list(
            dict.fromkeys(
                P.absolute_url(BASE, n.attributes.get("content"))
                for n in tree.css('meta[property="og:image"]')
                if n.attributes.get("content")
            )
        )
        if not images and data.get("image"):
            images = [str(data["image"])]
        url_type, url_rooms = _url_type(url)
        kind_label = (heading or title_raw).split(",")[0]
        extras = [P.text_of(li) for li in tree.css("ul.extras li")]
        return RawItem(
            external_id=m.group(1),
            url=url,
            title=title_raw,
            price=price,
            currency=currency,
            image_url=images[0] if images else None,
            images=images,
            description=P.clean_text(description, 8000),
            condition=Condition.UNKNOWN,
            location=location,
            city=city,
            district=district,
            property_type=url_type or bg.canonical_property_type(kind_label),
            area_m2=area,
            rooms=url_rooms or bg.rooms_from_digit(kind_label) or bg.rooms_from_word(kind_label),
            floor=floor,
            total_floors=total_floors,
            year_built=int(year_m.group(1)) if year_m else None,
            attrs={k: v for k, v in {"features": features, "extras": extras}.items() if v},
        )

    async def fetch_item(self, url: str) -> RawItem | None:
        result = await self.fetch(url, tier=FetchTier.HTTP, ttl=0)
        if not result.ok:
            return None
        item = self.parse_item(result.text, url)
        if item is None:
            self.degraded = True
        return item
