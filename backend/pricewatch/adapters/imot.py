"""imot.bg - the largest Bulgarian property portal.

Why a Python adapter and not YAML:

1. **Encoding.** imot.bg still serves `windows-1251`, declared only in a
   `<meta>` tag; the shared fetcher reads it from there (`decode_body`).
2. **No query-string search.** The "fast search" form on imot.bg posts a
   pile of internal numeric region ids (`mainRegion`, `subRegion`, ...) that
   only exist inside the page's own JS, so there is no keyword search to
   hang a `{query}` URL template off. What imot.bg *does* have is a clean,
   crawlable path taxonomy:

       https://www.imot.bg/obiavi/prodazhbi/grad-<city>[/<segment>][/p-<page>]

   where `<segment>` is *either* a neighbourhood slug ("vitosha") *or* a
   property-type slug ("dvustaen", "kashta", "partsel", ...) - imot.bg
   overloads the same URL position for both, so an adapter can only pick one
   at a time (we prefer property_type/rooms when both are given, since a
   watch is usually "flats in Sofia" rather than "flats in one district").

URL parameter mapping (discovered by browsing https://www.imot.bg):
    city              -> "grad-<transliterated-city>" path segment
                          (e.g. "София" -> "grad-sofiya"), from CITY_SLUGS.
    property_type/rooms -> a second path segment picked from PROPERTY_SLUGS
                          (e.g. rooms=2 -> "dvustaen", property_type="къща" -> "kashta")
    page              -> "/p-<n>" suffix (page 1 has no suffix)
    min/max price, districts, area -> imot.bg has no URL params for these on
                          the public path; we filter client-side after
                          parsing instead of dropping the constraint.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator

from loguru import logger
from selectolax.lexbor import LexborNode as Node

from pricewatch.adapters import _bg_realestate as bg
from pricewatch.adapters.base import BaseAdapter, SourceSpec
from pricewatch.core.enums import Condition, FetchTier, ListingKind, SourceKind
from pricewatch.core.schemas import Filters, RawItem
from pricewatch.scraping import parse as P

BASE = "https://www.imot.bg"

# Oblast-capital cities imot.bg exposes as "grad-<slug>" (from the site's own
# nav; the same 28 the API/menu use). Not exhaustive of every BG town, but
# covers every city a watch is realistically set on.
CITY_SLUGS = bg.city_slugs()

# Property-type / room-count -> URL segment (also overloads the "district"
# slot in imot.bg's path). Values confirmed against the site's own nav links.
PROPERTY_SLUGS: dict[str, str] = {
    "studio": "ednostaen",
    "maisonette": "mezonet",
    "house": "kashta",
    "villa": "vila",
    "plot": "partsel",
    "land": "partsel",
    "office": "ofis",
    "shop": "magazin",
    "warehouse": "sklad",
    "garage": "garazh-parkomyasto",
    "едностаен": "ednostaen",
    "двустаен": "dvustaen",
    "тристаен": "tristaen",
    "четиристаен": "chetiristaen",
    "многостаен": "mnogostaen",
    "мезонет": "mezonet",
    "ателие": "atelie-tavan",
    "къща": "kashta",
    "вила": "vila",
    "парцел": "partsel",
    "офис": "ofis",
    "магазин": "magazin",
    "склад": "sklad",
    "гараж": "garazh-parkomyasto",
    "хотел": "hotel",
}
ROOMS_TO_SLUG = {1: "ednostaen", 2: "dvustaen", 3: "tristaen", 4: "chetiristaen", 5: "mnogostaen"}

# The unsegmented city feed is overwhelmingly apartments. A browse with no
# selected type therefore needs small, explicit category slices or houses and
# land never make it into the adapter-wide result cap.
ALL_TYPE_SEGMENTS: tuple[str | None, ...] = (
    None,
    "kashta",
    "vila",
    "partsel",
    "ofis",
    "magazin",
    "sklad",
    "garazh-parkomyasto",
    "hotel",
)


class ImotBgAdapter(BaseAdapter):
    spec = SourceSpec(
        country="BG",
        slug="imot",
        name="Imot.bg",
        kind=SourceKind.REAL_ESTATE,
        base_url=BASE,
        default_tier=FetchTier.HTTP,
        rate_limit_rps=0.2,
        schedule_minutes=180,
        cache_ttl_seconds=1800,
        notes="windows-1251 encoded; decoded from its <meta> charset",
    )
    listing_kind = ListingKind.REAL_ESTATE

    # -- URL building --------------------------------------------------------
    def _segment_for(self, filters: Filters) -> str | None:
        if filters.property_type:
            slug = PROPERTY_SLUGS.get(filters.property_type.strip().lower())
            if slug:
                return slug
        if filters.min_rooms and filters.min_rooms == filters.max_rooms:
            slug = ROOMS_TO_SLUG.get(filters.min_rooms)
            if slug:
                return slug
        return None

    def _segments_for_crawl(self, filters: Filters) -> tuple[str | None, ...]:
        segment = self._segment_for(filters)
        if segment or filters.property_type or filters.min_rooms or filters.max_rooms:
            return (segment,)
        return ALL_TYPE_SEGMENTS

    def _list_url(self, city_slug: str, segment: str | None, page: int) -> str:
        parts = [
            BASE,
            "obiavi",
            "prodazhbi",
            city_slug if city_slug.startswith("oblast-") else f"grad-{city_slug}",
        ]
        if segment:
            parts.append(segment)
        url = "/".join(parts)
        if page > 1:
            url += f"/p-{page}"
        return url

    def _city_slug(self, city: str | None) -> str:
        if not city:
            return "sofiya"
        key = city.strip().lower()
        key = re.sub(r"^(град|гр\.)\s+", "", key)
        return CITY_SLUGS.get(key, key.replace(" ", "-"))

    def _guess_from_query(self, query: str) -> tuple[str, str | None]:
        """No free-text search exists on imot.bg (see module docstring), so a
        query is best-effort tokenised into a known city + property segment
        and handed to the same URL builder `crawl()` uses."""
        lowered = query.lower()
        city_slug = "sofiya"
        for name, slug in CITY_SLUGS.items():
            if name in lowered:
                city_slug = slug
                break
        segment = None
        for word, slug in PROPERTY_SLUGS.items():
            if word in lowered:
                segment = slug
                break
        if segment is None:
            rooms = bg.rooms_from_word(lowered)
            if rooms:
                segment = ROOMS_TO_SLUG.get(rooms)
        return city_slug, segment

    # -- parsing --------------------------------------------------------
    def _item_from_node(self, node: Node) -> RawItem | None:
        title_a = node.css_first(".zaglavie a.title")
        if title_a is None:
            return None
        href = title_a.attributes.get("href")
        url = P.canonical_url(P.absolute_url(BASE, href) or "") if href else None
        if not url:
            return None

        loc_node = title_a.css_first("location")
        location_text = P.text_of(loc_node) if loc_node else None
        # title text includes the <location> child's text (selectolax text(deep=True)
        # concatenates children); strip it back off to get the bare title word.
        full_title = P.text_of(title_a)
        title_prefix = full_title[: -len(location_text)].strip() if location_text else full_title
        title_word = re.sub(r"^Продава\s+", "", title_prefix, flags=re.IGNORECASE).strip()
        display_title = f"{title_prefix}, {location_text}" if location_text else title_prefix

        price_text = P.select_text(node, ".price div")
        price, currency = P.parse_price(price_text, "EUR")

        info_text = P.select_text(node, ".info")
        area = bg.area_m2(info_text)
        floor, total_floors = bg.floor_and_total(info_text)
        year = bg.year_built(info_text) if "въведен" in (info_text or "").lower() else None
        rooms, prop_type = bg.rooms_and_type(title_word)
        city, district = bg.split_location(location_text)

        # `.photo img` also matches a "BEST"/"NOVA" promo-badge <img> that
        # sorts first in the DOM; `.pic` is the class the real thumbnail
        # always carries.
        image = P.select_attr(node, ".photo img.pic", "src") or P.select_attr(
            node, ".photo img.pic", "data-src"
        )
        seller = P.select_text(node, ".seller .name") or None

        external_id = P.id_from_url(url, r"obiava-(\w+)-")

        return RawItem(
            external_id=external_id,
            url=url,
            title=display_title or title_word,
            price=price,
            currency=currency,
            image_url=P.absolute_url(BASE, image) if image else None,
            description=P.clean_text(info_text, 2000),
            seller=seller,
            condition=Condition.UNKNOWN,
            location=location_text,
            city=city,
            district=district,
            property_type=prop_type,
            area_m2=area,
            rooms=rooms,
            floor=floor,
            total_floors=total_floors,
            year_built=year,
            attrs={"raw_info": info_text} if info_text else {},
        )

    async def _crawl_url(
        self,
        city_slug: str,
        segment: str | None,
        filters: Filters,
        empty_first: list[str] | None = None,
    ) -> AsyncIterator[RawItem]:
        """Yield one category's listings.

        imot.bg renders an exhausted or empty category as a normal page with no
        cards, so an empty page is the end of results, not breakage. A first
        page with no cards is reported through `empty_first`; the caller flags
        the run degraded only if every category came back empty.
        """
        seen: set[str] = set()
        count = 0
        pages = max(1, filters.max_pages)
        for page in range(1, pages + 1):
            url = self._list_url(city_slug, segment, page)
            result = await self.fetch(url)
            if not result.ok:
                if result.blocked:
                    logger.warning("imot: blocked fetching {}", url)
                break
            tree = P.parse_html(result.text)
            nodes = tree.css('div[id^="ida"]')
            if not nodes:
                if page == 1:
                    if empty_first is None:
                        self.degraded = True
                        logger.warning("imot: selector matched nothing on {}", url)
                    else:
                        empty_first.append(url)
                break
            for node in nodes:
                item = self._item_from_node(node)
                if item is None or item.external_id in seen:
                    continue
                seen.add(item.external_id)
                if (
                    filters.region
                    and filters.property_type
                    and bg.canonical_property_type(item.property_type) != filters.property_type
                ):
                    continue
                if not bg.within_filters(item, filters):
                    continue
                yield item
                count += 1
                if count >= filters.limit:
                    return

    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        city_slug, segment = self._guess_from_query(query) if query else ("sofiya", None)
        if filters.region:
            async for item in self.crawl(None, filters):
                yield item
            return
        if filters.city:
            city_slug = self._city_slug(filters.city)
        segment = self._segment_for(filters) or segment
        async for item in self._crawl_url(city_slug, segment, filters):
            yield item

    async def crawl(self, query: str | None, filters: Filters) -> AsyncIterator[RawItem]:
        if query:
            async for item in self.search(query, filters):
                yield item
            return
        city_slug = self._city_slug(filters.city)
        segments = self._segments_for_crawl(filters)
        if filters.region:
            from pricewatch.core.places import area_key
            from pricewatch.core.text import transliterate

            region_slug = self._city_slug(filters.region)
            city_slug = f"oblast-{region_slug}"
            if filters.city:
                if area_key(filters.city) == area_key(filters.region):
                    city_slug = region_slug
                else:
                    slug = transliterate(area_key(filters.city)).replace(" ", "-")
                    segments = (f"gr-{slug}", f"s-{slug}")
        quota = max(1, (filters.limit + len(segments) - 1) // len(segments))
        sliced = filters.model_copy(update={"limit": quota})
        seen: set[str] = set()
        empty_first: list[str] = []
        for segment in segments:
            async for item in self._crawl_url(city_slug, segment, sliced, empty_first):
                if item.external_id in seen:
                    continue
                seen.add(item.external_id)
                yield item
        if len(segments) > 1 and len(empty_first) == len(segments):
            self.degraded = True
            logger.warning(
                "imot: selector matched nothing on any category, e.g. {}", empty_first[0]
            )
        elif len(segments) == 1 and empty_first:
            # A single requested category may legitimately be empty in a small
            # city; note it without flagging the source as broken.
            logger.info("imot: no listings on {}", empty_first[0])

    async def fetch_item(self, url: str) -> RawItem | None:
        result = await self.fetch(url, ttl=0)
        if not result.ok:
            return None
        tree = P.parse_html(result.text)

        raw_title = P.select_text(tree, ".advHeader .title") or P.select_text(tree, "h1")
        if not raw_title:
            self.degraded = True
            return None
        title_word = re.sub(r"^Продава\s+", "", raw_title, flags=re.IGNORECASE).strip()

        location_text = P.select_text(tree, ".advHeader .info .location")
        city, district = bg.split_location(location_text)
        title = f"{raw_title}, {location_text}" if location_text else raw_title

        price_text = P.select_text(tree, ".adPrice .cena")
        price, currency = P.parse_price(price_text, "EUR")

        params_text = P.select_text(tree, ".adParams")
        area = bg.area_m2(params_text)
        floor, total_floors = bg.floor_and_total(params_text)
        year = bg.year_built(params_text) if "въведен" in (params_text or "").lower() else None

        description = P.select_text(tree, ".moreInfo .text") or None
        # The lightbox carousel (#owlcarousel img.carouselimg) lazy-loads via
        # data-src and holds the full-size gallery, unlike the small preview
        # thumbs elsewhere on the page.
        images = [
            img
            for n in tree.css("#owlcarousel img.carouselimg")
            if (
                img := P.absolute_url(BASE, n.attributes.get("data-src") or n.attributes.get("src"))
            )
        ]
        seller = P.select_text(tree, ".dealer2023 .name") or None

        rooms, prop_type = bg.rooms_and_type(title_word)
        external_id = P.id_from_url(url, r"obiava-(\w+)-")

        return RawItem(
            external_id=external_id,
            url=P.canonical_url(url),
            title=title,
            price=price,
            currency=currency,
            image_url=images[0] if images else None,
            images=images,
            description=P.clean_text(description, 8000),
            seller=seller,
            location=location_text or None,
            city=city,
            district=district,
            property_type=prop_type,
            area_m2=area,
            rooms=rooms,
            floor=floor,
            total_floors=total_floors,
            year_built=year,
        )
