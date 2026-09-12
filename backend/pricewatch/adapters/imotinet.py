"""Imoti.net real-estate adapter.

The portal currently challenges plain HTTP clients, so it starts at the browser
tier. Parsing is intentionally based on semantic links and text rather than
hashed frontend classes.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from urllib.parse import quote_plus

from selectolax.parser import HTMLParser, Node

from pricewatch.adapters import _bg_realestate as bg
from pricewatch.adapters.base import BaseAdapter, SourceSpec
from pricewatch.core.enums import Condition, FetchTier, ListingKind, SourceKind
from pricewatch.core.schemas import Filters, RawItem
from pricewatch.scraping import parse as P

BASE = "https://www.imoti.net"
_ID = re.compile(r"(?:offer|obiava|imot)[-_/](\d+)", re.I)
_EUR = re.compile(r"(\d[\d\s.,]*)\s*(?:€|EUR)", re.I)


class ImotiNetAdapter(BaseAdapter):
    spec = SourceSpec(
        slug="imotinet",
        name="Imoti.net",
        kind=SourceKind.REAL_ESTATE,
        base_url=BASE,
        default_tier=FetchTier.BROWSER,
        rate_limit_rps=0.1,
        schedule_minutes=240,
        cache_ttl_seconds=3600,
        notes="JS-heavy portal; browser tier is used because plain HTTP is challenged.",
    )
    listing_kind = ListingKind.REAL_ESTATE

    def _search_url(self, query: str | None, filters: Filters, page: int) -> str:
        terms = query or " ".join(filter(None, [filters.city, filters.property_type]))
        return f"{BASE}/bg/obiavi?search={quote_plus(terms or 'имот')}&page={page}"

    def _item(self, node: Node) -> RawItem | None:
        link = node.css_first('a[href*="obiava"], a[href*="offer"], a[href*="imot"]')
        href = link.attributes.get("href") if link else None
        url = P.absolute_url(BASE, href)
        title = P.select_text(node, "h2, h3, .title, [itemprop=name]") or P.text_of(link)
        if not url or not title:
            return None
        url = P.canonical_url(url)
        text = P.text_of(node)
        match = _EUR.search(text)
        price, currency = P.parse_price(match.group(1) if match else P.select_text(node, ".price, [itemprop=price]"), "EUR")
        location = P.select_text(node, ".location, .address, [itemprop=address]")
        city, district = bg.split_location(location)
        rooms = bg.rooms_from_digit(title) or bg.rooms_from_word(title)
        return RawItem(
            external_id=(_ID.search(url).group(1) if _ID.search(url) else P.id_from_url(url)),
            url=url,
            title=title,
            price=price,
            currency=currency,
            image_url=P.absolute_url(BASE, P.select_attr(node, "img", "src") or P.select_attr(node, "img", "data-src")),
            description=P.select_text(node, ".description, .text") or None,
            condition=Condition.UNKNOWN,
            location=location or None,
            city=city,
            district=district,
            property_type=bg.canonical_property_type(title),
            area_m2=bg.area_m2(text),
            rooms=rooms,
        )

    def parse_search(self, html: str) -> list[RawItem]:
        tree = HTMLParser(html)
        nodes = tree.css('[itemtype*="RealEstateListing"], .offer, .listing, .property-item, article')
        return [item for node in nodes if (item := self._item(node))]

    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        async for item in self.crawl(query, filters):
            yield item

    async def crawl(self, query: str | None, filters: Filters) -> AsyncIterator[RawItem]:
        count = 0
        for page in range(1, max(1, min(filters.max_pages, 5)) + 1):
            result = await self.fetch(self._search_url(query, filters, page))
            if not result.ok:
                break
            items = self.parse_search(result.text)
            if not items:
                self.degraded = True
                break
            for item in items:
                yield item
                count += 1
                if count >= filters.limit:
                    return

    async def fetch_item(self, url: str) -> RawItem | None:
        result = await self.fetch(url, ttl=0)
        if not result.ok:
            return None
        tree = HTMLParser(result.text)
        data = P.extract_jsonld_product(tree)
        if data:
            price, currency = P.parse_price(data.get("price"), data.get("currency") or "EUR")
            title = str(data["title"])
            return RawItem(external_id=P.id_from_url(url, r"(\d+)$"), url=P.canonical_url(url), title=title, price=price, currency=currency, image_url=data.get("image"), description=P.clean_text(data.get("description"), 10000), condition=Condition.UNKNOWN, property_type=bg.canonical_property_type(title), area_m2=bg.area_m2(title + " " + str(data.get("description") or "")), rooms=bg.rooms_from_digit(title) or bg.rooms_from_word(title))
        nodes = tree.css('[itemtype*="RealEstateListing"], main, article')
        return self._item(nodes[0]) if nodes else None
