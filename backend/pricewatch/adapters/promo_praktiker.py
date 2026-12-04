"""Praktiker (praktiker.bg) promotions and brochure.

Verified against the live site, 2026-10:

* praktiker.bg is the Videolux SAP Spartacus storefront (same platform as
  Technopolis). The promo listings are "predefined product lists":
  ``/bg/c/Promotions`` and ``/bg/c/weekly-offers`` redirect to dated URLs
  such as ``/bg/PredefinedProductList/01-10-2026-21-10-2026/c/Promotions``;
  the date segment is the campaign validity.
* The SSR HTML is unreliable for this: pages the server has not rendered
  recently come back as a ~13 KB "Please enable JavaScript" shell (weekly
  offers almost always did). The storefront's own XHR is used instead:

      https://api.praktiker.bg/videoluxcommercewebservices/v2/praktiker/products/search
        ?query=:relevance:allCategories:<code>&categoryCode=<code>
        &pageSize=92&currentPage=N&fields=<storefront field list>&lang=bg&curr=EUR
        Accept: application/json

  Both ``categoryCode`` and the ``allCategories`` query are needed (without
  ``categoryCode`` the filter is silently dropped), and ``fields`` must be the
  storefront's exact list - a hand-trimmed list returns ``{}``. The response
  includes ``categoryUrl`` (the dated URL), ``pagination`` and ``products``.
  Pages take 5-16 s server-side.
* Promo cards carry only the promo price ("От брошурата"); the regular price is
  not published, so ``old_price`` stays None. Free gifts come as
  ``potentialPromotions[].freeGifts``.
* The brochure is an Offerista (broshura.bg) white-label viewer at
  ``ad.praktiker.bg/broshuraPraktiker/`` whose ``data-brochure`` attribute is
  JSON with title, validity and pages; page images live on
  media.marktjagd.com as ``<id>_<w>x<h>.webp``.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from datetime import date, datetime
from typing import Any
from urllib.parse import urlencode

from loguru import logger
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from pricewatch.adapters._promo import ChainAdapter
from pricewatch.adapters.base import SourceSpec
from pricewatch.core.enums import SourceKind
from pricewatch.promos.schemas import BrochureItem, PromoItem
from pricewatch.scraping.fetcher import default_headers

BASE = "https://praktiker.bg"
API = "https://api.praktiker.bg"
SEARCH = f"{API}/videoluxcommercewebservices/v2/praktiker/products/search"
# Copied verbatim from the storefront bundle (occ.endpoints.productSearch).
FIELDS = (
    "products(DEFAULT,averageRating,images(FULL),classifications,manufacturer,numberOfReviews,"
    "categories(FULL),baseOptions,baseProduct,variantOptions,variantType,potentialPromotions(FULL)),"
    "facets,breadcrumbs,pagination(DEFAULT),sorts(DEFAULT),freeTextSearch,currentQuery,minPrice,"
    "maxPrice,breadcrumbDatas,spellingSuggestion"
)
LISTINGS = ("Promotions", "weekly-offers")
BROCHURE_URL = "https://ad.praktiker.bg/broshuraPraktiker/"
PAGE_SIZE = 92
MAX_PAGES = 15  # per listing; Promotions is ~1300 items (15 pages), weekly ~450 (5)
_DATED = re.compile(r"/PredefinedProductList/(\d{2}-\d{2}-\d{4})-(\d{2}-\d{2}-\d{4})/c/([^/?#]+)")


def search_url(listing: str, page: int) -> str:
    return f"{SEARCH}?" + urlencode(
        {
            "query": f":relevance:allCategories:{listing}",
            "categoryCode": listing,
            "pageSize": PAGE_SIZE,
            "currentPage": page,
            "fields": FIELDS,
            "lang": "bg",
            "curr": "EUR",
        }
    )


def campaign_from_url(category_url: str | None) -> tuple[str | None, date | None, date | None]:
    """'/PredefinedProductList/01-10-2026-21-10-2026/c/Promotions' ->
    ('01-10-2026-21-10-2026', 2026-10-01, 2026-10-21)."""
    match = _DATED.search(category_url or "")
    if not match:
        return None, None, None
    start, end = (datetime.strptime(g, "%d-%m-%Y").date() for g in match.group(1, 2))
    return f"{match.group(1)}-{match.group(2)}", start, end


def _image(product: dict[str, Any]) -> str | None:
    images = product.get("images") or []
    if isinstance(images, dict):  # SSR TransferState shape: {PRIMARY: {fmt: {...}}}
        images = [v for group in images.values() for v in (group or {}).values()]
    primary = [
        i for i in images if isinstance(i, dict) and i.get("imageType", "PRIMARY") == "PRIMARY"
    ]
    for img in sorted(primary or images, key=lambda i: i.get("format") != "videoluxGrid"):
        url = img.get("url") if isinstance(img, dict) else None
        if url:
            return url if url.startswith("http") else f"{API}{url}"
    return None


def _gifts(product: dict[str, Any]) -> str | None:
    names = [
        gift.get("description")
        for promo in product.get("potentialPromotions") or []
        for gift in promo.get("freeGifts") or []
        if gift.get("description")
    ]
    return ("Подарък: " + "; ".join(dict.fromkeys(names))) if names else None


def parse_search(
    payload: str | dict[str, Any], listing: str = "Promotions"
) -> tuple[list[PromoItem], dict[str, Any]]:
    """One OCC search page -> (promo items, pagination)."""
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            return [], {}
    if not isinstance(payload, dict):
        return [], {}
    campaign, valid_from, valid_to = campaign_from_url(payload.get("categoryUrl"))
    items: list[PromoItem] = []
    for product in payload.get("products") or []:
        code = str(product.get("code") or "").strip()
        name = (product.get("name") or "").strip()
        if not code or not name:
            continue
        price = (product.get("price") or {}).get("value")
        categories = product.get("categories") or []
        path = product.get("url") or ""
        items.append(
            PromoItem(
                chain="praktiker",
                external_id=f"{code}:{campaign or listing}",
                title=name,
                url=f"{BASE}/bg{path}" if path.startswith("/") else None,
                image_url=_image(product),
                price=float(price) if isinstance(price, int | float) else None,
                currency=(product.get("price") or {}).get("currencyIso") or "EUR",
                raw_category=(categories[0].get("name") if categories else None),
                description=_gifts(product),
                valid_from=valid_from,
                valid_to=valid_to,
                raw={"code": code, "ean": product.get("ean"), "listing": listing},
            )
        )
    return items, payload.get("pagination") or {}


def is_portal_fallback(html: str) -> bool:
    """True when ad.praktiker.bg redirects to Broshura.bg home between campaigns."""
    lowered = html.lower()
    return "broshura.bg" in lowered and "is-layout-whitelabel" not in lowered


def parse_brochure(html: str, url: str = BROCHURE_URL) -> BrochureItem | None:
    """The Offerista viewer's `data-brochure` JSON -> one BrochureItem."""
    node = HTMLParser(html).css_first("[data-brochure]")
    if node is None:
        return None
    try:
        data = json.loads(node.attributes.get("data-brochure") or "")
    except json.JSONDecodeError:
        return None
    pages = (data.get("pageResult") or {}).get("pages") or []
    cover = None
    img = pages[0].get("image") if pages else None
    if isinstance(img, dict) and img.get("id") and img.get("width") and img.get("height"):
        # The viewer requests scaled renditions as <id>_<w>x<h>.webp.
        scaled_h = round(img["height"] * 400 / img["width"])
        cover = f"https://{img.get('url') or 'media.marktjagd.com'}/{img['id']}_400x{scaled_h}.webp"

    def _d(raw: str | None) -> date | None:
        try:
            return datetime.fromisoformat(raw).date() if raw else None
        except ValueError:
            return None

    return BrochureItem(
        chain="praktiker",
        external_id=f"offerista-{data.get('id')}",
        title=data.get("title") or "Брошура Практикер",
        url=url,
        cover_url=cover,
        page_count=(data.get("pageResult") or {}).get("total") or len(pages) or None,
        valid_from=_d(data.get("validFrom")),
        valid_to=_d(data.get("validTo")),
    )


class PraktikerPromoAdapter(ChainAdapter):
    spec = SourceSpec(
        country="BG",
        slug="promo_praktiker",
        name="Praktiker offers",
        kind=SourceKind.CHAIN,
        base_url=BASE,
        schedule_minutes=360,
        rate_limit_rps=0.3,
        cache_ttl_seconds=3600,
        notes="OCC products/search for the Promotions and weekly-offers lists "
        "(92/page, ~20 requests); Offerista brochure viewer. Promo price only.",
    )
    chains = ("praktiker",)

    async def promotions(self) -> AsyncIterator[PromoItem]:
        headers = default_headers()
        headers["Accept"] = "application/json"
        seen: set[str] = set()
        for listing in LISTINGS:
            page, pages = 0, 1
            while page < pages and page < MAX_PAGES:
                res = await self.fetch(search_url(listing, page), headers=headers)
                if not res.ok:
                    logger.info("praktiker: {} page {} failed ({})", listing, page, res.status)
                    if page > 0:
                        self.degraded = True
                    break
                items, pagination = parse_search(res.text, listing)
                pages = int(pagination.get("totalPages") or 0)
                for item in items:
                    if item.external_id not in seen:
                        seen.add(item.external_id)
                        yield item
                page += 1
        if not seen:
            self.degraded = True

    async def brochures(self) -> AsyncIterator[BrochureItem]:
        res = await self.fetch(BROCHURE_URL)
        if not res.ok:
            return
        item = parse_brochure(res.text)
        if item is None:
            if not is_portal_fallback(res.text):
                self.degraded = True
            return
        yield item
