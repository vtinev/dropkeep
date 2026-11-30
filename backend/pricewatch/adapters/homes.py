"""homes.bg - the second-largest Bulgarian property portal.

Unlike imot.bg, homes.bg's React frontend calls a plain JSON API for its
listing grid (`GET /api/offers`) and embeds a full JSON state blob
(`window.__PRELOADED_STATE__`) in every offer detail page - both are
"structured data" per the decision order in docs/ADDING_A_SOURCE.md, so this
adapter talks to those directly instead of scraping rendered HTML.

URL / query-parameter mapping (reverse-engineered from
`https://www.homes.bg/static/js/client.*.js` - the front end's own bundle
builds these same query strings; grep for `typeId`, `apartmentType`,
`priceFrom`, `areaFrom`, `startIndex` in that file to re-derive if it ever
changes):

    GET https://www.homes.bg/api/offers?<params>

    typeId            category: ApartmentSell | ApartmentRent | HouseSell |
                       HouseRent | LandParcel | LandAgro. From Filters.property_type.
    locationId        oblast-capital city id, 1..28 (LOCATION_IDS). From Filters.city.
    apartmentType[]   room count / sub-type, 1=едностаен .. 5=многостаен,
                       6=мезонет, 7=ателие/таван, 8=стая, 9=гараж
                       (ROOM_TO_APARTMENT_TYPE). From Filters.min_rooms==max_rooms
                       or a property_type word.
    priceFrom/priceTo From Filters.min_price_eur / max_price_eur.
    areaFrom/areaTo   From Filters.min_area_m2 / max_area_m2.
    startIndex/       0-based result window, 20 per "page" (mirrors the site's
    stopIndex         own infinite-scroll batches: page N -> [20N, 20N+19]).
    neighbourhoods[]  district id - *not* used here: homes.bg has no public
                       endpoint that maps a district name to its id, so
                       Filters.districts is applied client-side instead
                       against the `location` string each item already carries.

Detail pages (`/offer/.../as<id>`) are ordinary server-rendered HTML but ship
`window.__PRELOADED_STATE__.data.offer` with everything the list API lacks:
floor, total_floors, furniture, heating, full description, full photo list.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from urllib.parse import urlencode

from loguru import logger

from pricewatch.adapters import _bg_realestate as bg
from pricewatch.adapters.base import BaseAdapter, SourceSpec
from pricewatch.core.enums import Condition, FetchTier, ListingKind, SourceKind
from pricewatch.core.schemas import Filters, RawItem
from pricewatch.scraping import parse as P

BASE = "https://www.homes.bg"
API = f"{BASE}/api/offers"
IMG_BASE = "https://g1.homes.bg"

# locationId 1..28: the oblast-capital cities, in the order homes.bg's own
# `Q` lookup array uses (see module docstring for how to re-derive).
LOCATION_IDS: dict[str, int] = {
    "софия": 1,
    "пловдив": 2,
    "варна": 3,
    "бургас": 4,
    "русе": 5,
    "стара загора": 6,
    "благоевград": 7,
    "велико търново": 8,
    "видин": 9,
    "враца": 10,
    "габрово": 11,
    "добрич": 12,
    "кърджали": 13,
    "кюстендил": 14,
    "ловеч": 15,
    "монтана": 16,
    "пазарджик": 17,
    "перник": 18,
    "плевен": 19,
    "разград": 20,
    "силистра": 22,
    "сливен": 23,
    "смолян": 24,
    "търговище": 25,
    "хасково": 26,
    "шумен": 27,
    "ямбол": 28,
}

TYPE_IDS = {
    "apartment_sell": "ApartmentSell",
    "apartment_rent": "ApartmentRent",
    "house_sell": "HouseSell",
    "house_rent": "HouseRent",
    "land": "LandParcel",
    "agro_land": "LandAgro",
}
ALL_SALE_TYPE_IDS = (
    TYPE_IDS["apartment_sell"],
    TYPE_IDS["house_sell"],
    TYPE_IDS["land"],
    TYPE_IDS["agro_land"],
)
# Bulgarian words -> homes.bg category, for Filters.property_type / free-text search.
PROPERTY_TYPE_WORDS: dict[str, str] = {
    "apartment": "ApartmentSell",
    "studio": "ApartmentSell",
    "maisonette": "ApartmentSell",
    "house": "HouseSell",
    "villa": "HouseSell",
    "plot": "LandParcel",
    "land": "LandParcel",
    "office": "ApartmentSell",
    "shop": "ApartmentSell",
    "warehouse": "ApartmentSell",
    "garage": "ApartmentSell",
    "апартамент": "ApartmentSell",
    "къща": "HouseSell",
    "вила": "HouseSell",
    "парцел": "LandParcel",
    "имот": "LandParcel",
    "земеделск": "LandAgro",
    "наем": "ApartmentRent",  # crude "оtdava pod naem" signal in free text
}

ROOM_TO_APARTMENT_TYPE = {1: 1, 2: 2, 3: 3, 4: 4, 5: 5}
APARTMENT_TYPE_WORDS = {
    "studio": 1,
    "maisonette": 6,
    "garage": 9,
    "мезонет": 6,
    "ателие": 7,
    "таван": 7,
    "стая": 8,
    "гараж": 9,
}

_PRELOADED_RE = re.compile(r"window\.__PRELOADED_STATE__\s*=\s*")


def _parse_preloaded_state(html: str) -> dict | None:
    m = _PRELOADED_RE.search(html)
    if not m:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(html, m.end())
    except (json.JSONDecodeError, ValueError):
        return None
    return obj


def _split_location(text: str | None) -> tuple[str | None, str | None, str | None]:
    city, district = bg.split_location(text, city_first=False)
    region = None
    # Homes writes "гр.Балчик, Добрич": settlement first, province/municipality last.
    if district and re.match(r"^(?:гр\.|град|с\.|село)\s*", district, re.I):
        settlement, _ = bg.split_location(district)
        if city in bg.SUPPORTED_CITIES and city != settlement:
            region = city
        city, district = settlement, None
    return city, district, region


def _image_url(photo: dict) -> str | None:
    name = photo.get("name")
    path = photo.get("path")
    if not name or not path:
        return None
    return f"{IMG_BASE}/{path}{name}o.jpg"


class HomesBgAdapter(BaseAdapter):
    spec = SourceSpec(
        country="BG",
        slug="homes",
        name="Homes.bg",
        kind=SourceKind.REAL_ESTATE,
        base_url=BASE,
        default_tier=FetchTier.FEED,  # plain JSON API, see module docstring
        rate_limit_rps=0.2,
        schedule_minutes=180,
        cache_ttl_seconds=1800,
    )
    listing_kind = ListingKind.REAL_ESTATE

    # -- URL / param building --------------------------------------------
    def _location_id(self, city: str | None) -> int:
        if not city:
            return 1
        key = re.sub(r"^(град|гр\.)\s+", "", city.strip().lower())
        if key not in LOCATION_IDS:
            raise ValueError(f"homes.bg does not support city {city!r}")
        return LOCATION_IDS[key]

    async def _resolve_location_id(self, filters: Filters) -> int:
        from pricewatch.core.places import area_key

        key = area_key(filters.city)
        if not key or key in LOCATION_IDS:
            return self._location_id(filters.city)
        url = f"{BASE}/api/locations?" + urlencode(
            {"search": filters.city, "typeId": self._type_id(filters)}
        )
        result = await self.fetch(url, ttl=86400)
        if not result.ok:
            raise RuntimeError("Homes.bg location lookup failed; please retry")
        choices = result.json()
        candidates = []
        for location_id, label in choices.items() if isinstance(choices, dict) else []:
            if area_key(label) != key:
                continue
            oblast = re.search(r"област\s+([^()]+)", label, re.I)
            if filters.region and oblast and area_key(oblast[1]) != area_key(filters.region):
                continue
            candidates.append(int(location_id))
        if len(candidates) != 1:
            raise ValueError(
                f"Homes.bg could not uniquely resolve {filters.city!r}; choose its region"
            )
        return candidates[0]

    def _type_id(self, filters: Filters, query: str | None = None) -> str:
        text = (filters.property_type or "") + " " + (query or "")
        text = text.lower()
        for word, type_id in PROPERTY_TYPE_WORDS.items():
            if word in text:
                return type_id
        return TYPE_IDS["apartment_sell"]

    def _type_ids_for_crawl(self, filters: Filters) -> tuple[str, ...]:
        if filters.property_type or filters.min_rooms or filters.max_rooms:
            return (self._type_id(filters),)
        return ALL_SALE_TYPE_IDS

    def _apartment_type(self, filters: Filters, query: str | None = None) -> int | None:
        if filters.min_rooms and filters.min_rooms == filters.max_rooms:
            mapped = ROOM_TO_APARTMENT_TYPE.get(filters.min_rooms)
            if mapped:
                return mapped
        text = ((filters.property_type or "") + " " + (query or "")).lower()
        for word, code in APARTMENT_TYPE_WORDS.items():
            if word in text:
                return code
        rooms = bg.rooms_from_word(text)
        return ROOM_TO_APARTMENT_TYPE.get(rooms) if rooms else None

    def _api_url(
        self,
        type_id: str,
        location_id: int,
        apartment_type: int | None,
        filters: Filters,
        start: int,
    ) -> str:
        params = [f"typeId={type_id}", f"locationId={location_id}"]
        if apartment_type:
            params.append(f"apartmentType[]={apartment_type}")
        if filters.min_price_eur:
            params.append(f"priceFrom={int(filters.min_price_eur)}")
        if filters.max_price_eur:
            params.append(f"priceTo={int(filters.max_price_eur)}")
        if filters.min_area_m2:
            params.append(f"areaFrom={int(filters.min_area_m2)}")
        if filters.max_area_m2:
            params.append(f"areaTo={int(filters.max_area_m2)}")
        params.append(f"startIndex={start}")
        params.append(f"stopIndex={start + 19}")
        return f"{API}?{'&'.join(params)}"

    # -- parsing --------------------------------------------------------
    def _item_from_result(self, raw: dict) -> RawItem | None:
        href = raw.get("viewHref")
        if not href:
            return None
        url = P.canonical_url(P.absolute_url(BASE, href) or "")
        title_raw = raw.get("title") or ""
        area = bg.area_m2(title_raw)
        rooms, prop_type = bg.rooms_and_type(title_raw.split(",")[0]) if title_raw else (None, None)

        location_text = raw.get("location")
        city, district, region = _split_location(location_text)

        price_info = raw.get("price") or {}
        price_val = price_info.get("value")
        price, currency = P.parse_price(
            str(price_val).replace(",", "") if price_val is not None else None,
            price_info.get("currency") or "EUR",
        )
        if price_info.get("period"):
            # Rentals ("/месец") aren't what a real-estate *price watch* wants
            # by default; still yield them, just note it for the pipeline.
            pass

        photos = raw.get("photos") or ([raw["photo"]] if raw.get("photo") else [])
        images = [img for p in photos if (img := _image_url(p))]

        title = f"{title_raw} - {location_text}" if location_text else title_raw or "Обява"

        return RawItem(
            external_id=f"{raw.get('type', 'as')}{raw['id']}",
            url=url,
            title=title,
            price=price,
            currency=currency,
            image_url=images[0] if images else None,
            images=images,
            description=P.clean_text(raw.get("description"), 2000),
            condition=Condition.UNKNOWN,
            location=location_text,
            city=city,
            district=district,
            property_type=prop_type,
            area_m2=area,
            rooms=rooms,
            attrs={
                **({"posted_relative": raw["time"]} if raw.get("time") else {}),
                **({"region": region} if region else {}),
            },
        )

    async def _crawl(
        self, type_id: str, location_id: int, apartment_type: int | None, filters: Filters
    ) -> AsyncIterator[RawItem]:
        seen: set[str] = set()
        count = 0
        pages = max(1, filters.max_pages)
        for page in range(pages):
            start = page * 20
            url = self._api_url(type_id, location_id, apartment_type, filters, start)
            result = await self.fetch(url, use_cache=True)
            if not result.ok:
                if result.blocked:
                    logger.warning("homes: blocked fetching {}", url)
                break
            try:
                data = result.json()
            except ValueError:
                self.degraded = True
                logger.warning("homes: non-JSON response from {}", url)
                break
            results = data.get("result") or []
            if "result" not in data:
                self.degraded = True
                logger.warning("homes: response has no result field for {}", url)
            for raw in results:
                item = self._item_from_result(raw)
                if item is None or item.external_id in seen:
                    continue
                seen.add(item.external_id)
                if filters.region and filters.city:
                    from pricewatch.core.property_locations import matches_location

                    if not matches_location(item, None, filters.city):
                        continue
                    item.attrs.setdefault("region", filters.region)
                if not bg.within_filters(item, filters):
                    continue
                yield item
                count += 1
                if count >= filters.limit:
                    return
            if not data.get("hasMoreItems"):
                break

    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        type_id = self._type_id(filters, query)
        location_id = (
            self._location_id(filters.city) if filters.city else self._location_id_from_query(query)
        )
        apartment_type = self._apartment_type(filters, query)
        async for item in self._crawl(type_id, location_id, apartment_type, filters):
            yield item

    def _location_id_from_query(self, query: str) -> int:
        lowered = (query or "").lower()
        for name, loc_id in LOCATION_IDS.items():
            if name in lowered:
                return loc_id
        return 1

    async def crawl(self, query: str | None, filters: Filters) -> AsyncIterator[RawItem]:
        if filters.region and not filters.city:
            raise ValueError("homes does not support whole-region searches")
        if query:
            async for item in self.search(query, filters):
                yield item
            return
        location_id = await self._resolve_location_id(filters)
        apartment_type = self._apartment_type(filters)
        type_ids = self._type_ids_for_crawl(filters)
        quota = max(1, (filters.limit + len(type_ids) - 1) // len(type_ids))
        sliced = filters.model_copy(update={"limit": quota})
        seen: set[str] = set()
        for type_id in type_ids:
            subtype = apartment_type if type_id == TYPE_IDS["apartment_sell"] else None
            async for item in self._crawl(type_id, location_id, subtype, sliced):
                if item.external_id in seen:
                    continue
                seen.add(item.external_id)
                yield item

    async def fetch_item(self, url: str) -> RawItem | None:
        result = await self.fetch(url, tier=FetchTier.HTTP, ttl=0)
        if not result.ok:
            return None
        state = _parse_preloaded_state(result.text)
        offer = (state or {}).get("data", {}).get("offer")
        if not offer:
            self.degraded = True
            return None

        address = offer.get("address") or {}
        # e.g. " Център, София" - homes.bg quirk: leading space, district first.
        location_text = address.get("city")
        location_stripped = location_text.strip() if location_text else None
        city, district, region = _split_location(location_stripped)

        price_info = offer.get("price") or {}
        price_str = str(price_info.get("value") or "").replace(",", "") or None
        price, currency = P.parse_price(price_str, price_info.get("currency") or "EUR")

        title_raw = offer.get("title") or ""
        rooms, prop_type = bg.rooms_and_type(title_raw.split(",")[0]) if title_raw else (None, None)
        area = bg.area_m2(title_raw)

        attrs_list = offer.get("attributes") or []
        attr_by_key = {a["key"]: a.get("value") for a in attrs_list if a.get("value")}
        # Unlike imot.bg's "7-ми ет. от 7" one-liner, homes.bg gives floor
        # ("7-ми") and total_floors ("7") as separate attributes; "Партер"
        # (ground floor) has no digit, so to_int() correctly yields None for it.
        floor_raw = attr_by_key.get("floor") or ""
        floor_num = 0 if floor_raw.strip().lower() == "партер" else P.to_int(floor_raw)
        total_floors = P.to_int(attr_by_key.get("total_floors"))
        description = attr_by_key.get("notes")
        year = bg.year_built(description) if description else None

        photos = offer.get("photos") or []
        images = [
            f"{IMG_BASE}/{p['path']}{p['name']}o.jpg"
            for p in photos
            if p.get("path") and p.get("name")
        ]

        coords = address.get("coordinates") or []
        lat, lon = (coords[0], coords[1]) if len(coords) == 2 else (None, None)

        seller = ((offer.get("contacts") or {}).get("agency") or {}).get("name")

        title = f"{title_raw} - {location_stripped}" if location_stripped else title_raw

        return RawItem(
            external_id=f"{offer.get('type', 'as')}{offer['id']}",
            url=P.canonical_url(url),
            title=title or "Обява",
            price=price,
            currency=currency,
            image_url=images[0] if images else None,
            images=images,
            description=P.clean_text(description, 8000),
            seller=seller,
            location=location_stripped,
            city=city,
            district=district,
            lat=lat,
            lon=lon,
            property_type=prop_type,
            area_m2=area,
            rooms=rooms,
            floor=floor_num,
            total_floors=total_floors,
            year_built=year,
            attrs={
                **{k: v for k, v in attr_by_key.items() if k != "notes"},
                **({"region": region} if region else {}),
            },
        )
