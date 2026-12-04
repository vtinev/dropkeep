"""ALO.bg property listings adapter (server-rendered HTML).

URL scheme (verified against the live site, 2026-10):

    https://www.alo.bg/obiavi/imoti-prodajbi/<category>/?region_id=R&location_ids=L[&price=MIN_MAX_EUR][&page=N]

* The bare category page (no ``region_id``) is only a region picker with no
  ads, and ``.../byregion/?region_id=R`` lists the towns inside an oblast - so
  a city must be resolved to ``(region_id, location_id)`` before anything can
  be crawled. The ids are stable database keys (the picker's SVG map embeds
  them as ``<circle region_id=.. location_id=..>``), so they are hard-coded in
  ``CITY_IDS`` rather than costing two extra requests per refresh at 0.15 rps.
* 30 ads per page; ``page=N`` paginates and an out-of-range page returns 404.
* ``price=100000_150000_EUR`` filters server-side; either bound may be empty
  (``price=_90000_EUR``). Sorting exists as ``order_by=price-asc|price-desc|
  time-desc|...`` but the default (newest/promoted first) is what a crawl wants.
* Cards come in two styles: promoted ``div.listtop-item`` (params in
  ``.ads-params-row`` title/value pairs) and regular ``div.listvip-item``
  (params in ``span.ads-params-multi[title]``). Both carry ``id="adrows_<id>"``.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from urllib.parse import urljoin

from loguru import logger
from selectolax.lexbor import LexborHTMLParser as HTMLParser
from selectolax.lexbor import LexborNode as Node

from pricewatch.adapters import _bg_realestate as bg
from pricewatch.adapters.base import BaseAdapter, SourceSpec
from pricewatch.core.enums import Condition, FetchTier, ListingKind, SourceKind
from pricewatch.core.schemas import Filters, RawItem
from pricewatch.scraping import parse as P

BASE = "https://www.alo.bg"

# PROPERTY_TYPES value -> ALO "imoti-prodajbi" sub-category slug.
_TYPE_PATH: dict[str, str] = {
    "apartment": "apartamenti-stai",
    "studio": "apartamenti-stai",
    "maisonette": "apartamenti-stai",
    "house": "kashti-vili",
    "house_floor": "kashti-vili",
    "villa": "kashti-vili",
    "plot": "parceli-za-zastroiavane-investicionni-proekti",
    "land": "zemedelska-zemia-gradini-lozia-gora",
    "office": "magazini-ofisi",
    "shop": "magazini-ofisi",
    "warehouse": "promishleni-pomeshtenia-skladove",
    "industrial": "promishleni-pomeshtenia-skladove",
    "garage": "garaji-parkomesta",
    "hotel": "hoteli-moteli",
    "restaurant": "zavedenia",
}
# Category slug -> property type assumed when a card does not say.
_PATH_DEFAULT_TYPE: dict[str, str] = {
    "apartamenti-stai": "apartment",
    "kashti-vili": "house",
    "parceli-za-zastroiavane-investicionni-proekti": "plot",
    "zemedelska-zemia-gradini-lozia-gora": "land",
    "magazini-ofisi": "shop",
    "promishleni-pomeshtenia-skladove": "warehouse",
    "garaji-parkomesta": "garage",
    "hoteli-moteli": "hotel",
    "zavedenia": "restaurant",
}
# Types that share a category with broader ones, so a crawl for them must
# filter cards client-side (ALO's own sub-type filter uses opaque value ids).
_STRICT_TYPES = {"studio", "maisonette", "house_floor"}
# Crawled when a property refresh names no type: the three that matter most.
_DEFAULT_CRAWL_TYPES = ("apartment", "house", "plot")

# City (lower-case) -> (region_id, location_id) of the oblast capital itself.
CITY_IDS: dict[str, tuple[int, int]] = {
    "благоевград": (1, 19),
    "бургас": (2, 300),
    "варна": (3, 554),
    "велико търново": (4, 734),
    "видин": (5, 1047),
    "враца": (6, 1191),
    "габрово": (7, 1351),
    "добрич": (8, 1846),
    "кърджали": (9, 2077),
    "кюстендил": (10, 2424),
    "ловеч": (11, 2595),
    "монтана": (12, 2734),
    "пазарджик": (13, 2849),
    "перник": (14, 3015),
    "плевен": (15, 3154),
    "пловдив": (16, 3333),
    "разград": (17, 3475),
    "русе": (18, 3564),
    "силистра": (19, 3677),
    "сливен": (20, 3792),
    "смолян": (21, 4008),
    "софия": (22, 4342),
    "стара загора": (23, 4550),
    "търговище": (24, 4765),
    "хасково": (25, 5027),
    "шумен": (26, 5191),
    "ямбол": (27, 5302),
}
_DEFAULT_CITY = "софия"
_CITY_PREFIX_RE = re.compile(r"^(град|гр\.)\s*", re.IGNORECASE)
_THOUSANDS_RE = re.compile(r"(?<=\d)[\s\xa0](?=\d{3}\b)")
_CARD_SELECTOR = "div.listtop-item, div.listvip-item"


def _city_key(city: str | None) -> str:
    return _CITY_PREFIX_RE.sub("", (city or "").strip().lower()).strip()


def _floor(text: str | None) -> int | None:
    """'5 етаж' -> 5, 'Партер' -> 0, 'Сутерен' -> -1, 'Последен етаж' -> None."""
    if not text:
        return None
    lowered = text.lower()
    if "партер" in lowered:
        return 0
    if "сутерен" in lowered:
        return -1
    m = re.search(r"\d+", lowered)
    return int(m.group(0)) if m else None


def _utility(text: str | None) -> bool | None:
    if not text:
        return None
    return not text.strip().lower().startswith(("без", "няма"))


class AloBgAdapter(BaseAdapter):
    spec = SourceSpec(
        country="BG",
        slug="alo",
        name="ALO.bg",
        kind=SourceKind.REAL_ESTATE,
        base_url=BASE,
        default_tier=FetchTier.HTTP,
        rate_limit_rps=0.15,
        schedule_minutes=240,
        cache_ttl_seconds=1800,
        notes=(
            "Server-rendered Bulgarian property classifieds: apartments, houses, plots, "
            "land, shops/offices, warehouses, garages, hotels and restaurants in all 27 "
            "oblast capitals."
        ),
    )
    listing_kind = ListingKind.REAL_ESTATE

    # -- URL building -----------------------------------------------------
    def _city_ids(self, city: str | None) -> tuple[int, int]:
        key = _city_key(city) or _DEFAULT_CITY
        if key not in CITY_IDS:
            raise ValueError(f"alo.bg does not support city {city!r}")
        return CITY_IDS[key]

    @staticmethod
    def _type_path(property_type: str | None) -> str:
        return _TYPE_PATH.get((property_type or "").strip().lower(), _TYPE_PATH["apartment"])

    def _url(
        self,
        filters: Filters,
        page: int = 1,
        property_type: str | None = None,
        location_id: int | None = None,
    ) -> str:
        region_id, location_id = (
            self._city_ids(filters.city)
            if not filters.region
            else (
                CITY_IDS[filters.region.casefold()][0],
                location_id,
            )
        )
        path = self._type_path(property_type or filters.property_type)
        url = f"{BASE}/obiavi/imoti-prodajbi/{path}/?region_id={region_id}" + (
            f"&location_ids={location_id}" if location_id else ""
        )
        if filters.min_price_eur or filters.max_price_eur:
            low = int(filters.min_price_eur) if filters.min_price_eur else ""
            high = int(filters.max_price_eur) if filters.max_price_eur else ""
            url += f"&price={low}_{high}_EUR"
        if page > 1:
            url += f"&page={page}"
        return url

    # -- parsing ----------------------------------------------------------
    @staticmethod
    def _params(node: Node) -> dict[str, str]:
        """Collect a card's label -> value pairs from either card style."""
        rows: dict[str, str] = {}
        for row in node.css(".ads-params-row"):
            key = P.select_text(row, ".ads-param-title").lower().rstrip(":").strip()
            value = P.select_text(row, ".ads-params-single")
            if key and value:
                rows.setdefault(key, value)
        for span in node.css("span.ads-params-multi[title]"):
            key = (span.attributes.get("title") or "").lower().strip()
            value = P.text_of(span)
            # Some values repeat their label ("Цена: 155 000 €", "Вид: Паркомясто").
            label = P.select_text(span, ".ads-param-name") or span.attributes.get("title") or ""
            if label and value.lower().startswith(label.lower()):
                value = value[len(label) :].lstrip(" :").strip()
            if key and value:
                rows.setdefault(key, value)
        return rows

    @staticmethod
    def _area(rows: dict[str, str]) -> float | None:
        for key in ("квадратура", "рзп", "площ"):
            text = rows.get(key)
            if text:
                area = bg.area_m2(_THOUSANDS_RE.sub("", text))
                if area:
                    return area
        return None

    def _item(self, node: Node, default_type: str | None = None) -> RawItem | None:
        url = P.select_attr(
            node, ".listtop-item-header a || .listvip-item-header a || a[href]", "href"
        )
        title = (
            P.select_text(node, ".listtop-item-title || .listvip-item-title || h3")
            or (node.attributes.get("title") or "").strip()
        )
        if not url or not title:
            return None
        rows = self._params(node)
        price, currency = P.parse_price(rows.get("цена"), "EUR")

        address = P.select_text(node, ".listtop-item-address || .listvip-item-address")
        city, district = bg.split_location(address, city_first=False)

        kind_text = next(
            (rows[k] for k in ("вид на имота", "етажност", "подходящ за", "вид") if rows.get(k)),
            None,
        )
        property_type = bg.canonical_property_type(kind_text) or default_type
        if property_type is None and "апартамент" in (kind_text or "").lower():
            property_type = "apartment"
        rooms = bg.rooms_from_word(rows.get("вид на имота")) or bg.rooms_from_digit(title)

        floor = _floor(rows.get("номер на етажа"))
        if floor is None:
            floor = _floor(rows.get("етаж"))

        image = P.select_attr(node, ".listtop-image-img || .listvip-image-img", "src")
        description = P.select_text(node, ".listtop-desc || .listvip-desc")
        seller = P.select_text(
            node, ".listtop-publisher span.hidden-xs || .listvip-publisher span.hidden-xs"
        )
        posted = node.css(".listtop-publisher span, .listvip-publisher span")

        attrs: dict[str, object] = {"alo_params": rows}
        if posted:
            attrs["posted_relative"] = P.text_of(posted[-1])
        for key, attr in (("вода", "has_water"), ("ток", "has_electricity")):
            available = _utility(rows.get(key))
            if available is not None:
                attrs[attr] = available

        absolute = urljoin(BASE + "/", url)
        external = (node.attributes.get("id") or "").removeprefix("adrows_")
        return RawItem(
            external_id=external or P.id_from_url(absolute, r"-(\d+)/?$"),
            url=P.canonical_url(absolute),
            title=title,
            price=price,
            currency=currency,
            image_url=P.absolute_url(BASE + "/", image),
            description=P.clean_text(description, 2000),
            seller=seller or None,
            location=address or None,
            city=city,
            district=district,
            property_type=property_type,
            area_m2=self._area(rows),
            rooms=rooms,
            floor=floor,
            year_built=bg.year_built(rows.get("година на строителство")),
            condition=Condition.UNKNOWN,
            in_stock=True,
            attrs=attrs,
        )

    def parse_search(self, html: str, property_type: str | None = None) -> list[RawItem]:
        """Parse one listing page; duplicates (same ad id) are dropped."""
        default_type = _PATH_DEFAULT_TYPE.get(self._type_path(property_type))
        items: list[RawItem] = []
        seen: set[str] = set()
        for node in HTMLParser(html).css(_CARD_SELECTOR):
            item = self._item(node, default_type)
            if item is None or item.external_id in seen:
                continue
            seen.add(item.external_id)
            items.append(item)
        return items

    # -- filtering --------------------------------------------------------
    @staticmethod
    def _matches(item: RawItem, filters: Filters, property_type: str | None) -> bool:
        if property_type in _STRICT_TYPES and item.property_type != property_type:
            return False
        return bg.within_filters(item, filters)

    # -- crawling ---------------------------------------------------------
    async def _crawl_type(
        self,
        property_type: str | None,
        filters: Filters,
        seen: set[str],
        location_id: int | None = None,
    ) -> AsyncIterator[RawItem]:
        count = 0
        for page in range(1, max(1, filters.max_pages) + 1):
            url = self._url(filters, page, property_type, location_id)
            result = await self.fetch(url)
            if not result.ok:
                if page == 1:
                    # A failed first page must surface as a degraded run, not
                    # as a silent "ok, 0 found".
                    self.degraded = True
                    logger.warning(
                        "alo: first page failed ({} {}) for {}",
                        result.status,
                        result.error or ("blocked" if result.blocked else ""),
                        url,
                    )
                break  # page > 1: 404 simply means we ran past the last page
            items = self.parse_search(result.text, property_type)
            if not items:
                if page == 1:
                    self.degraded = True
                    logger.warning("alo: no listing cards parsed on {}", url)
                break
            fresh = 0
            for item in items:
                # Promoted cards can repeat across pages; dedupe within the crawl.
                if item.external_id in seen:
                    continue
                seen.add(item.external_id)
                fresh += 1
                if not self._matches(item, filters, property_type):
                    continue
                yield item
                count += 1
                if count >= filters.limit:
                    return
            if fresh == 0 or len(items) < 30:
                break  # last page (short) or the site is repeating itself

    def _types_for(self, filters: Filters, query: str | None = None) -> tuple[str, ...]:
        if filters.property_type:
            return (filters.property_type.strip().lower(),)
        if query:
            guessed = bg.canonical_property_type(query)
            if guessed in _TYPE_PATH:
                return (guessed,)
            return ("apartment",)
        return _DEFAULT_CRAWL_TYPES

    @staticmethod
    def _city_from_query(query: str | None) -> str | None:
        lowered = (query or "").lower()
        return next((name for name in CITY_IDS if name in lowered), None)

    async def _run(self, filters: Filters, types: tuple[str, ...]) -> AsyncIterator[RawItem]:
        location_id = None
        if filters.region and filters.city:
            from pricewatch.core.places import area_key
            from pricewatch.core.property_locations import settlements

            if area_key(filters.city) == area_key(filters.region):
                choices = [{"value": filters.region, "id": CITY_IDS[filters.region.casefold()][1]}]
            else:
                choices = await settlements(filters.region)
            chosen = next(
                (
                    item
                    for item in choices
                    if item["value"].casefold() == filters.city.strip().casefold()
                ),
                None,
            )
            if chosen is None:
                chosen = next(
                    (item for item in choices if area_key(item["value"]) == area_key(filters.city)),
                    None,
                )
            if chosen is None:
                raise ValueError(f"alo.bg could not resolve {filters.city!r} in {filters.region}")
            location_id = chosen["id"]
        quota = max(1, (filters.limit + len(types) - 1) // len(types))
        sliced = filters.model_copy(update={"limit": quota}) if len(types) > 1 else filters
        seen: set[str] = set()
        for property_type in types:
            async for item in self._crawl_type(property_type, sliced, seen, location_id):
                yield item

    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        if not filters.city:
            city = self._city_from_query(query)
            if city:
                filters = filters.model_copy(update={"city": city})
        async for item in self._run(filters, self._types_for(filters, query)):
            yield item

    async def crawl(self, query: str | None, filters: Filters) -> AsyncIterator[RawItem]:
        if query:
            async for item in self.search(query, filters):
                yield item
            return
        async for item in self._run(filters, self._types_for(filters)):
            yield item
