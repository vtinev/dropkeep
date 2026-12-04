"""Technopolis.bg adapter.

Technopolis is an Angular (SAP Commerce Cloud / Spartacus storefront) SPA that
is server-side rendered ("ng-server-context=\"ssr\"" on <app-root>). Every SSR
page embeds Angular's TransferState as a JSON blob:

    <script id="ng-state" type="application/json">{"cx-state": {...}}</script>

`cx-state.product.search.results.products` holds the full search-result list
(code, name, price, currency, url, images, stock) for search pages, and
`cx-state.product.details.entities.<code>.details.value` holds the same shape
(plus description/brand/breadcrumbs) for single product pages. This is far
more complete and stable than scraping the rendered DOM (which has no
"product"/"price" CSS classes to hook into pre-hydration - selectolax only
ever sees the server-rendered shell before Angular's own JS runs).

Two things had to be reverse engineered from the shipped JS bundle
(main-*.js), not guessed:
  - The search route is a path segment, not a query string:
    /bg/search/<query> - a bare "?q=<query>" is silently ignored by the SSR
    route and returns an empty results state.
  - Pagination is `?currentPage=<n>` (0-indexed), confirmed by fetching page 0
    and 1 and observing different `pagination.currentPage` values and
    different leading product codes.

No login/OAuth call is made or attempted; everything here comes from the
same public SSR HTML a browser would receive.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote

from loguru import logger
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from pricewatch.adapters.base import BaseAdapter, SourceSpec
from pricewatch.core.enums import Condition, FetchTier, SourceKind
from pricewatch.core.schemas import Filters, RawItem
from pricewatch.scraping import parse as P

_CODE_FROM_URL = re.compile(r"/p/(\d+)/?$")


def _extract_ng_state(html: str) -> dict[str, Any] | None:
    tree = HTMLParser(html)
    node = tree.css_first("script#ng-state")
    if node is None:
        return None
    try:
        return json.loads(node.text(deep=True))
    except json.JSONDecodeError as exc:
        logger.debug("technopolis: failed to decode ng-state: {}", exc)
        return None


def _best_image(images: Any) -> tuple[str | None, list[str]]:
    """`images` is `{"PRIMARY": {"<format>": {"url": ...}, ...}, "GALLERY": {...}}`.
    Prefer a grid/product-sized primary image; collect the rest as extras."""
    if not isinstance(images, dict):
        return None, []
    urls: list[str] = []
    primary: str | None = None
    for role, by_format in images.items():
        if not isinstance(by_format, dict):
            continue
        for fmt, entry in by_format.items():
            url = (entry or {}).get("url") if isinstance(entry, dict) else None
            if not url:
                continue
            if (
                role == "PRIMARY"
                and primary is None
                and fmt in {"videoluxGrid", "videoluxProduct", "product"}
            ):
                primary = url
            urls.append(url)
    return primary or (urls[0] if urls else None), urls


class TechnopolisAdapter(BaseAdapter):
    spec = SourceSpec(
        country="BG",
        slug="technopolis",
        name="Technopolis",
        kind=SourceKind.RETAILER,
        base_url="https://www.technopolis.bg",
        default_tier=FetchTier.HTTP,
        rate_limit_rps=0.2,
        schedule_minutes=180,
        cache_ttl_seconds=3600,
        notes=(
            "Angular SSR storefront; scraped via the ng-state TransferState JSON "
            "blob, not CSS selectors. Search route is a path segment "
            "(/bg/search/<query>), pagination is ?currentPage=<0-indexed>."
        ),
    )
    listing_kind = None  # produces offers

    def _item_from_product(self, product: dict[str, Any]) -> RawItem | None:
        code = product.get("code")
        name = product.get("name") or product.get("nameHtml")
        rel_url = product.get("url")
        if not code or not name or not rel_url:
            return None
        url = P.canonical_url(P.absolute_url(self.spec.base_url, rel_url) or rel_url)

        price_data = product.get("price") or {}
        price, currency = P.parse_price(
            price_data.get("value"), price_data.get("currencyIso") or "EUR"
        )

        image, images = _best_image(product.get("images"))

        stock = product.get("stock") or {}
        status = str(stock.get("stockLevelStatus") or "").lower()
        in_stock = status not in {"outofstock", "notavailable"} and bool(
            product.get("purchasable", True)
        )

        brand = product.get("manufacturer")
        if isinstance(brand, dict):
            brand = brand.get("name")

        categories = product.get("categories") or []
        category = None
        if categories and isinstance(categories, list) and isinstance(categories[0], dict):
            category = categories[0].get("name")

        return RawItem(
            external_id=str(code),
            url=url,
            title=str(name),
            price=price,
            currency=currency,
            image_url=image,
            images=images,
            description=P.clean_text(product.get("description"), 8000),
            condition=Condition.NEW,
            in_stock=in_stock,
            brand=brand if isinstance(brand, str) else None,
            category=category,
        )

    def _search_url(self, query: str, page: int) -> str:
        q = quote(query or "", safe="")
        url = f"{self.spec.base_url}/bg/search/{q}"
        if page > 0:
            url += f"?currentPage={page}"
        return url

    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        seen: set[str] = set()
        count = 0
        pages = max(1, min(filters.max_pages, 5))
        for page in range(pages):
            url = self._search_url(query, page)
            result = await self.fetch(url)
            if not result.ok:
                if result.blocked:
                    logger.warning("technopolis: blocked fetching {}", url)
                break
            state = _extract_ng_state(result.text)
            results = (
                (((state or {}).get("cx-state") or {}).get("product") or {})
                .get("search", {})
                .get("results")
            )
            if results is None:
                # ng-state missing or restructured entirely - that's a
                # redesign, not "no results".
                self.degraded = True
                logger.warning("technopolis: no product.search.results in ng-state on {}", url)
                break
            products = results.get("products")
            if products is None:
                self.degraded = True
                logger.warning("technopolis: results present but no 'products' key on {}", url)
                break
            if not products:
                break  # legitimate zero-results page
            for product in products:
                item = self._item_from_product(product)
                if item is None or item.external_id in seen:
                    continue
                seen.add(item.external_id)
                yield item
                count += 1
                if count >= filters.limit:
                    return

    async def fetch_item(self, url: str) -> RawItem | None:
        result = await self.fetch(url, ttl=0)
        if not result.ok:
            return None
        state = _extract_ng_state(result.text)
        entities = (
            (((state or {}).get("cx-state") or {}).get("product") or {})
            .get("details", {})
            .get("entities")
        )
        if not entities:
            self.degraded = True
            return None

        code_match = _CODE_FROM_URL.search(url)
        entity = entities.get(code_match.group(1)) if code_match else None
        if entity is None:
            # Fall back to the (only, usually) entity present.
            entity = next(iter(entities.values()), None)
        details = ((entity or {}).get("details") or {}).get("value")
        if not details:
            self.degraded = True
            return None
        return self._item_from_product(details)
