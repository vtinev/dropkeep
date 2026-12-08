"""Small Bulgarian retailer adapters sharing resilient structured-data parsing.

These storefronts change CSS frequently, so the parser accepts schema.org
Product markup first and a deliberately broad set of common card selectors as
a fallback. Detail pages always use JSON-LD/OpenGraph through the same path.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from typing import ClassVar
from urllib.parse import quote_plus

from selectolax.lexbor import LexborHTMLParser as HTMLParser
from selectolax.lexbor import LexborNode as Node

from dropkeep.adapters.base import BaseAdapter, SourceSpec
from dropkeep.core.enums import Condition, FetchTier, SourceKind
from dropkeep.core.schemas import Filters, RawItem
from dropkeep.scraping import parse as P
from dropkeep.scraping.fetcher import default_headers

_CARD_SELECTORS = (
    '[itemtype*="schema.org/Product"], [itemtype*="Product"], '
    ".product-item, .product-card, .product-box, .product, article.product, "
    "tm-product-item, li.sProduct, .productListItem"
)
_TITLE = '[itemprop="name"], .product-item-link, .product-name, .product-title, .productTitle, .fs-product-title, a.title, a.plttl, .name, h2, h3 || .title'
_LINK = 'a[itemprop="url"], .product-item-link, .product-name a, .product-title a, a.title, a.plttl, h2 a, h3 a, a'
_PRICE = '[itemprop="price"], .special-price, .final-price, .product-price, .productPrice, .productPriceElement, .new-price.eu, .price'
_IMAGE = 'img[itemprop="image"], .product-image img, img'
_SKU = re.compile(r"(?:sku|product|prod|item|code)[-_/]([a-z0-9]{4,})|(?:-p-|/p/)(\d+)", re.I)
_EUR = re.compile(r"(\d[\d\s.,]*)\s*(?:€|EUR)\b", re.I)


def _attr_or_text(node: Node | None, attr: str = "content") -> str | None:
    if node is None:
        return None
    return node.attributes.get(attr) or P.text_of(node) or None


class _RetailerAdapter(BaseAdapter):
    search_template: ClassVar[str]

    def _url(self, query: str, page: int) -> str:
        return self.search_template.format(query=quote_plus(query), page=page)

    def _item(self, node: Node, page_url: str) -> RawItem | None:
        title = P.select_text(node, _TITLE)
        href = P.select_attr(node, _LINK, "href")
        url = P.absolute_url(self.spec.base_url, href)
        if not title or not url:
            return None
        url = P.canonical_url(url)
        price_node = node.css_first(_PRICE)
        raw_price = _attr_or_text(price_node)
        currency = price_node.attributes.get("currency") if price_node else None
        if raw_price and (match := _EUR.search(P.text_of(node))):
            raw_price, currency = match.group(1), "EUR"
        price, currency = P.parse_price(raw_price, currency or "EUR")
        sku = (
            node.attributes.get("data-product")
            or node.attributes.get("data-sku")
            or P.select_attr(node, '[itemprop="sku"]', "content")
            or P.select_attr(node, 'input[name="code"]', "value")
        )
        match = _SKU.search(url)
        matched_id = next((value for value in match.groups() if value), None) if match else None
        external_id = sku or matched_id or P.id_from_url(url)
        image = (
            P.select_attr(node, _IMAGE, "data-src")
            or P.select_attr(node, _IMAGE, "data-aload")
            or P.select_attr(node, _IMAGE, "src")
        )
        # Some shops render a loader until a separate request supplies the photo.
        if image and re.search(r"/loading\d*\.gif(?:\?|$)", image, re.I):
            image = None
        return RawItem(
            external_id=str(external_id),
            url=url,
            title=title,
            price=price,
            currency=currency,
            image_url=P.absolute_url(self.spec.base_url, image),
            condition=Condition.NEW,
            in_stock="изчерпан" not in P.text_of(node).lower(),
        )

    def parse_search(self, html: str, page_url: str) -> list[RawItem]:
        tree = HTMLParser(html)
        items: list[RawItem] = []
        seen: set[str] = set()
        for node in tree.css(_CARD_SELECTORS):
            item = self._item(node, page_url)
            if item and item.external_id not in seen:
                seen.add(item.external_id)
                items.append(item)
        return items

    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        yielded = 0
        for page in range(1, max(1, min(filters.max_pages, 5)) + 1):
            url = self._url(query, page)
            result = await self.fetch(url)
            if not result.ok:
                if page == 1:
                    # A failed first page is an error, not a search with no results.
                    what = (
                        "blocked by the site's anti-bot check"
                        if result.blocked
                        else "search failed"
                    )
                    raise RuntimeError(
                        f"{self.spec.slug}: {what} (HTTP {result.status}: {result.error})"
                    )
                break
            items = self.parse_search(result.text, url)
            if not items:
                self.degraded = True
                break
            for item in items:
                yield item
                yielded += 1
                if yielded >= filters.limit:
                    return

    async def fetch_item(self, url: str) -> RawItem | None:
        result = await self.fetch(url, ttl=0)
        if not result.ok:
            return None
        tree = HTMLParser(result.text)
        data = P.extract_jsonld_product(tree)
        if data:
            price, currency = P.parse_price(data.get("price"), data.get("currency") or "EUR")
            return RawItem(
                external_id=str(data.get("sku") or P.id_from_url(url)),
                url=P.canonical_url(url),
                title=str(data["title"]),
                price=price,
                currency=currency,
                image_url=P.absolute_url(self.spec.base_url, data.get("image")),
                description=P.clean_text(data.get("description"), 8000),
                brand=data.get("brand"),
                condition=Condition.NEW,
                in_stock=P.jsonld_in_stock(str(data.get("availability") or "")),
            )
        meta = P.extract_meta(tree)
        title = meta.get("og:title")
        if not title:
            return None
        price, currency = P.parse_price(
            meta.get("product:price:amount"), meta.get("product:price:currency") or "EUR"
        )
        return RawItem(
            external_id=P.id_from_url(url),
            url=P.canonical_url(url),
            title=title,
            price=price,
            currency=currency,
            image_url=meta.get("og:image"),
            description=meta.get("og:description"),
            condition=Condition.NEW,
        )


class TechnomarketAdapter(_RetailerAdapter):
    spec = SourceSpec(
        country="BG",
        slug="technomarket",
        name="Technomarket",
        kind=SourceKind.RETAILER,
        base_url="https://www.technomarket.bg",
        default_tier=FetchTier.HTTP,
        schedule_minutes=180,
        notes="Public search pages with structured product cards.",
    )
    search_template = "https://www.technomarket.bg/search?query={query}&page={page}"


_OZONE_APP = re.compile(r'"applicationId":"(\w+)"')
_OZONE_INDEX = re.compile(r'"indexName":"(\w+)"')
_OZONE_KEY = re.compile(r'"infiniteScrollEnabled":\w+,"apiKey":"([^"]+)"|"apiKey":"([^"]+)"')


def ozone_search_config(html: str) -> tuple[str, str, str] | None:
    """Application id, products index and search-only key from an Ozone page.

    Ozone's storefront draws its search results in the browser from an Algolia
    index. Every page carries the public, search-only settings its own script uses.
    """
    app, index, key = _OZONE_APP.search(html), _OZONE_INDEX.search(html), _OZONE_KEY.search(html)
    if not (app and index and key):
        return None
    return app.group(1), f"{index.group(1)}_products", key.group(1) or key.group(2)


def ozone_item(hit: dict) -> RawItem | None:
    url, title = hit.get("url"), hit.get("name")
    if not url or not title:
        return None
    eur = (hit.get("price") or {}).get("EUR") or {}
    price = eur.get("default")
    image = hit.get("image_url") or hit.get("thumbnail_url")
    return RawItem(
        external_id=str(hit.get("sku") or hit.get("objectID") or P.id_from_url(url)),
        url=P.canonical_url(url),
        title=str(title),
        price=float(price) if isinstance(price, int | float) else None,
        currency="EUR",
        image_url=f"https:{image}" if image and image.startswith("//") else image,
        brand=hit.get("oz_common_brand") or None,
        condition=Condition.NEW,
        in_stock=not hit.get("oz_out_of_stock"),
    )


class OzoneAdapter(_RetailerAdapter):
    spec = SourceSpec(
        country="BG",
        slug="ozone",
        name="Ozone.bg",
        kind=SourceKind.RETAILER,
        base_url="https://www.ozone.bg",
        default_tier=FetchTier.HTTP,
        schedule_minutes=180,
        notes=(
            "Search through the public Algolia index the storefront itself queries; "
            "JSON-LD detail parsing. Two requests per search."
        ),
    )
    search_template = "https://www.ozone.bg/catalogsearch/result/?q={query}&page={page}"

    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        page = await self.fetch(self._url(query, 1))
        if not page.ok:
            what = "blocked by the site's anti-bot check" if page.blocked else "search failed"
            raise RuntimeError(f"ozone: {what} (HTTP {page.status}: {page.error})")
        config = ozone_search_config(page.text)
        if config is None:
            self.degraded = True
            return
        app, index, key = config
        result = await self.fetch(
            f"https://{app}-dsn.algolia.net/1/indexes/{index}/query",
            tier=FetchTier.FEED,
            method="POST",
            json_body={"query": query, "hitsPerPage": max(1, min(filters.limit, 100))},
            headers={
                "X-Algolia-Application-Id": app,
                "X-Algolia-API-Key": key,
                "Referer": f"{self.spec.base_url}/",
            },
            use_cache=False,
            escalate=False,
        )
        if not result.ok:
            raise RuntimeError(f"ozone: search index failed (HTTP {result.status}: {result.error})")
        try:
            hits = json.loads(result.text).get("hits") or []
        except ValueError:
            self.degraded = True
            return
        yielded = 0
        for hit in hits:
            item = ozone_item(hit)
            if item is None:
                continue
            yield item
            yielded += 1
            if yielded >= filters.limit:
                return


class ArdesAdapter(_RetailerAdapter):
    spec = SourceSpec(
        country="BG",
        slug="ardes",
        name="Ardes.bg",
        kind=SourceKind.RETAILER,
        base_url="https://ardes.bg",
        default_tier=FetchTier.HTTP,
        schedule_minutes=180,
        notes="Server-rendered catalogue search; EUR is preferred when dual prices are shown.",
    )
    search_template = "https://ardes.bg/products?q={query}&page={page}"


class JarComputersAdapter(_RetailerAdapter):
    spec = SourceSpec(
        country="BG",
        slug="jarcomputers",
        name="JAR Computers",
        kind=SourceKind.RETAILER,
        base_url="https://www.jarcomputers.com",
        default_tier=FetchTier.HTTP,
        schedule_minutes=240,
        notes="Large public catalogue; conservative request schedule.",
    )
    search_template = "https://www.jarcomputers.com/search?q={query}&page={page}"

    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        async for item in super().search(query, filters):
            if item.image_url is None:
                # Match the shop's AJAX photo lookup. Include the SKU in the URL
                # because the shared response cache is keyed by URL, not POST body.
                result = await self.fetch(
                    f"{self.spec.base_url}/ajax/product_details?code={quote_plus(item.external_id)}",
                    method="POST",
                    data={"code": item.external_id},
                    headers={**default_headers(item.url), "X-Requested-With": "XMLHttpRequest"},
                    escalate=False,
                )
                if result.ok:
                    try:
                        data = result.json()
                    except ValueError:
                        data = None
                    image = data.get("thumb") if isinstance(data, dict) else None
                    if isinstance(image, str) and image.strip():
                        item.image_url = P.absolute_url(self.spec.base_url, image)
            yield item


class PlesioAdapter(_RetailerAdapter):
    spec = SourceSpec(
        country="BG",
        slug="plesio",
        name="Plesio",
        kind=SourceKind.RETAILER,
        base_url="https://plesio.bg",
        default_tier=FetchTier.HTTP,
        schedule_minutes=240,
        notes="Public Bulgarian office and technology catalogue.",
    )
    search_template = "https://plesio.bg/search.html?keyword={query}&page={page}"
