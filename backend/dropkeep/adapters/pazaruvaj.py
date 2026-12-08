"""Pazaruvaj.com price-comparison adapter.

The public search endpoint returns server-rendered product boxes.  Each box has
an immutable ``p<id>`` identifier and a first-party comparison URL; we retain
that URL instead of the long, short-lived merchant redirect.  Pazaruvaj also
embeds product/category metadata in ``data-dl-si``, while the currently shown
price is taken from the rendered price element (the metadata still contains
legacy BGN values after the site's EUR display switch).
"""

from __future__ import annotations

import html as html_lib
import json
import re
from collections.abc import AsyncIterator
from urllib.parse import quote_plus

from loguru import logger
from selectolax.lexbor import LexborHTMLParser as HTMLParser
from selectolax.lexbor import LexborNode as Node

from dropkeep.adapters.base import BaseAdapter, SourceSpec
from dropkeep.core.enums import Condition, FetchTier, SourceKind
from dropkeep.core.schemas import Filters, RawItem
from dropkeep.scraping import parse as P

_PRODUCT_ID = re.compile(r"p(\d+)")
_PRODUCT_ID_URL = re.compile(r"-p(\d+)(?:/|$)", re.I)
_GPU_MODEL = re.compile(r"\b(?:rtx|gtx|rx)\s*[- ]?\d{3,4}(?:\s*(?:ti|super|xt|xtx))?\b", re.I)


def _metadata(tree: HTMLParser, product_id: str) -> dict:
    node = tree.css_first(f"#dl-si-{product_id}")
    raw = node.attributes.get("data-dl-si") if node else None
    if not raw:
        return {}
    try:
        return json.loads(html_lib.unescape(raw))
    except (TypeError, json.JSONDecodeError):
        return {}


def _item_from_box(tree: HTMLParser, box: Node) -> RawItem | None:
    raw_id = box.attributes.get("data-akpid", "")
    match = _PRODUCT_ID.fullmatch(raw_id)
    if not match:
        return None
    product_id = match.group(1)
    data = _metadata(tree, product_id).get("item") or {}

    title = P.select_text(box, ".name h2") or str(data.get("item_name") or "")
    detail_url = P.select_attr(box, "a.ak-info.hidden-xs || a.ak-info || .name h2 a", "href")
    if not title or not detail_url:
        return None

    price_text = P.select_text(box, ".top-right a.price || .top-right .price || .visible-xs .price")
    price, currency = P.parse_price(price_text, "EUR")
    image = P.select_attr(box, ".image-link-container img", "src") or P.select_attr(
        box, ".image-link-container img", "data-lazy-src"
    )
    seller = P.select_text(box, ".top-right .offer-num || .visible-xs .offer-num") or None
    description = P.clean_text(P.select_text(box, ".description"), 8000)

    categories = [
        str(data.get(key))
        for key in ("item_category", "item_category2", "item_category3", "item_category4")
        if data.get(key)
    ]
    category = categories[-1] if categories else None

    return RawItem(
        external_id=product_id,
        url=P.canonical_url(P.absolute_url("https://www.pazaruvaj.com", detail_url) or detail_url),
        title=title,
        price=price,
        currency=currency,
        image_url=P.absolute_url("https://www.pazaruvaj.com", image),
        description=description,
        seller=seller,
        condition=Condition.NEW,
        in_stock=price is not None,
        brand=str(data.get("item_brand")) if data.get("item_brand") else None,
        category=category,
        attrs={"category_path": categories, "comparison_source": "Pazaruvaj"},
    )


class PazaruvajAdapter(BaseAdapter):
    spec = SourceSpec(
        country="BG",
        slug="pazaruvaj",
        name="Pazaruvaj",
        kind=SourceKind.AGGREGATOR,
        base_url="https://www.pazaruvaj.com",
        default_tier=FetchTier.HTTP,
        rate_limit_rps=0.15,
        schedule_minutes=180,
        cache_ttl_seconds=3600,
        notes=(
            "Public server-rendered comparison search. Uses product IDs and first-party "
            "comparison URLs; curl-cffi handles the site's TLS/browser fingerprinting."
        ),
    )
    listing_kind = None

    async def fetch(self, url: str, **kw):
        # Cloudflare in front of Pazaruvaj answers the Chrome and Firefox TLS profiles
        # with a challenge page but serves the Safari one (checked 2026-12-08).
        kw.setdefault("impersonate", "safari")
        return await super().fetch(url, **kw)

    def _search_url(self, query: str) -> str:
        return f"{self.spec.base_url}/CategorySearch.php?st={quote_plus(query)}"

    @staticmethod
    def _queries(query: str) -> list[str]:
        """Pazaruvaj sometimes returns zero for over-specified GPU queries."""
        out = [query]
        model = _GPU_MODEL.search(query)
        if model:
            simpler = " ".join(model.group(0).replace("-", " ").split())
            if simpler.casefold() != query.casefold():
                out.append(simpler)
        return out

    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        seen: set[str] = set()
        failures: list[str] = []
        candidates = self._queries(query)
        for candidate in candidates:
            result = await self.fetch(self._search_url(candidate))
            if not result.ok:
                failures.append(f"HTTP {result.status}: {result.error}")
                if result.blocked:
                    # An anti-bot challenge is not "no products": report it so the
                    # search shows an error and the runner backs the source off.
                    raise RuntimeError(
                        f"pazaruvaj: blocked by the site's anti-bot check (HTTP {result.status})"
                    )
                logger.warning(
                    "pazaruvaj: search failed (HTTP {}): {}", result.status, result.error
                )
                continue

            tree = HTMLParser(result.text)
            boxes = tree.css("#normal-product-list .product-box, #product-list .product-box")
            if not boxes and tree.css_first("#product-list") is None:
                self.degraded = True
                logger.warning("pazaruvaj: product list markup not found")
                return

            for box in boxes:
                item = _item_from_box(tree, box)
                if item is None or item.external_id in seen:
                    continue
                seen.add(item.external_id)
                yield item
                if len(seen) >= filters.limit:
                    return
            if boxes:
                return
        if len(failures) == len(candidates):
            # Every request failed (for example, the chosen fetch tier cannot run here):
            # that is an error, not a search with no results.
            raise RuntimeError(f"pazaruvaj: search failed ({failures[-1]})")

    async def fetch_item(self, url: str) -> RawItem | None:
        """Refresh through search because a no-offers detail page has no price.

        The product title is present on every detail page even when its offers
        have disappeared.  Searching that title gives us the current product
        box when it remains available.
        """
        result = await self.fetch(url, ttl=0)
        if not result.ok:
            return None
        tree = HTMLParser(result.text)
        wanted = _PRODUCT_ID_URL.search(url)
        title = P.select_text(tree, "h1.hidden-xs || h1.visible-xs")
        if not title:
            return None
        async for item in self.search(title, Filters(limit=30, max_pages=1)):
            if wanted is None or item.external_id == wanted.group(1):
                return item
        return None
