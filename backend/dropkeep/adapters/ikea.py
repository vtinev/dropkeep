"""IKEA Bulgaria full-catalog adapter (Atcom SSR HTML, same tile markup as promo_ikea)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from urllib.parse import quote

from selectolax.lexbor import LexborHTMLParser as HTMLParser
from selectolax.lexbor import LexborNode as Node

from dropkeep.adapters.base import BaseAdapter, Filters, RawItem, SourceSpec
from dropkeep.adapters.promo_ikea import BASE, _category_path, _clean, _price_of
from dropkeep.core.enums import Condition, FetchTier, SourceKind
from dropkeep.scraping import parse as P


def _clean_url(raw_href: str | None) -> str | None:
    url = P.absolute_url(BASE, raw_href)
    if not url:
        return None
    return P.canonical_url(url.replace("www.ikea.bg:443", "www.ikea.bg"))


def _item_from_tile(tile: Node) -> RawItem | None:
    sku = tile.attributes.get("data-product")
    if not sku:
        return None

    price = _price_of(tile.css_first(".price-module__current-price"))
    if price is None:
        return None

    name_node = tile.css_first(".price-module__name-decorator")
    desc_node = tile.css_first(".price-module__description")
    name = _clean(name_node.text()) if name_node else ""
    desc = _clean(desc_node.text()) if desc_node else ""
    title = " ".join(part for part in (name, desc) if part)
    if not title:
        return None

    link = tile.css_first("a.at-product-tile__url")
    url = _clean_url(link.attributes.get("href")) if link else None
    if not url:
        return None

    img = tile.css_first("img")
    image = (img.attributes.get("data-src") or img.attributes.get("src")) if img else None
    image_url = P.absolute_url(BASE, image) if image else None

    path = _category_path(tile)
    return RawItem(
        external_id=str(sku),
        url=url,
        title=title,
        price=price,
        currency="EUR",
        image_url=image_url,
        images=[image_url] if image_url else [],
        condition=Condition.NEW,
        in_stock=True,
        brand="IKEA",
        category=" / ".join(path) if path else None,
    )


class IkeaAdapter(BaseAdapter):
    spec = SourceSpec(
        country="BG",
        slug="ikea",
        name="IKEA Bulgaria",
        kind=SourceKind.RETAILER,
        base_url=BASE,
        default_tier=FetchTier.HTTP,
        rate_limit_rps=0.2,
        schedule_minutes=180,
        cache_ttl_seconds=3600,
        notes=(
            "Atcom SSR storefront (same platform as ikea.gr). Full-catalog search "
            "at /search-results/?query=<query>&pg=<1-indexed>; prices come from "
            "data-price-container JSON on .price-module__current-price."
        ),
    )
    listing_kind = None  # produces offers

    def _search_url(self, query: str, page: int) -> str:
        q = quote(query or "", safe="")
        url = f"{self.spec.base_url}/search-results/?query={q}"
        if page > 1:
            url += f"&pg={page}"
        return url

    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        seen: set[str] = set()
        count = 0
        pages = max(1, min(filters.max_pages, 5))
        for page in range(1, pages + 1):
            url = self._search_url(query, page)
            result = await self.fetch(url)
            if not result.ok:
                break
            tree = HTMLParser(result.text)
            tiles = tree.css("div.at-product-tile")
            if not tiles:
                break
            page_added = 0
            for tile in tiles:
                item = _item_from_tile(tile)
                if item is None or item.external_id in seen:
                    continue
                seen.add(item.external_id)
                yield item
                page_added += 1
                count += 1
                if count >= filters.limit:
                    return
            if page_added == 0:
                break

    async def fetch_item(self, url: str) -> RawItem | None:
        result = await self.fetch(url, ttl=0)
        if not result.ok:
            return None
        tree = HTMLParser(result.text)
        price = _price_of(tree.css_first(".price-module__current-price"))
        title_node = tree.css_first("h1")
        title = _clean(title_node.text()) if title_node else ""
        if price is None or not title:
            self.degraded = True
            return None

        clean = _clean_url(url) or url
        sku = clean.rstrip("/").rsplit("/", 1)[-1]
        img = tree.css_first("meta[property='og:image']")
        image = img.attributes.get("content") if img else None
        return RawItem(
            external_id=sku,
            url=clean,
            title=title,
            price=price,
            currency="EUR",
            image_url=image,
            images=[image] if image else [],
            condition=Condition.NEW,
            in_stock=True,
            brand="IKEA",
        )
