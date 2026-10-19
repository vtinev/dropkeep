"""Mr. Bricolage (mr-bricolage.bg) brochure products and brochure.

Verified against the live site, 2026-10:

* mr-bricolage.bg is a client-rendered SAP Spartacus SPA (no SSR), backed by
  the public OCC API at ``https://api.mr-bricolage.bg/occ/v2/bricolage-spa``.
  Responses are XML unless ``Accept: application/json`` is sent.
* The active brochure is the CMS component
  ``cms/components/BricolageActiveBrochureContainerComponent`` (5 KB): its
  ``brochure.brochureLink`` is an iPaper flipbook on catalogs.mr-bricolage.bg
  and ``brochureListLink`` is ``/products-brochure?categoryCode=allproducts``.
  The component's start/end times are a CMS display window, not the campaign.
* "All products in the brochure" is
  ``categories/allproducts/products/all?fields=FULL&pageSize=100&currentPage=N``
  (100 is the server's maximum). Each product carries ``price``, the
  crossed-out ``strikePrice`` and ``promotionPercentBadge`` - but no category.
  The ``category`` facet's 3-digit top-level codes (001 Баня ... 011
  Строителство) partition the list exactly, so querying
  ``query=:price-asc:category:<code>`` per top-level category yields every
  item once with its category label. (The default relevance sort is unstable
  across pages - page 2 repeats page-1 items - so a price sort is used.)
* The campaign period is printed in the flipbook's terms text (embedded in
  ``window.staticSettings.pageTexts``): "важат за посочения период
  (01.10. - 21.10.2026 г.)".
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from datetime import date
from typing import Any
from urllib.parse import quote, urlparse

from loguru import logger

from pricewatch.adapters._promo import ChainAdapter
from pricewatch.adapters.base import SourceSpec
from pricewatch.core.enums import SourceKind
from pricewatch.promos.schemas import BrochureItem, PromoItem
from pricewatch.scraping.fetcher import default_headers

SITE = "https://mr-bricolage.bg"
API = "https://api.mr-bricolage.bg"
OCC = f"{API}/occ/v2/bricolage-spa"
COMPONENT_URL = f"{OCC}/cms/components/BricolageActiveBrochureContainerComponent?lang=bg&curr=EUR"
PAGE_SIZE = 100
MAX_REQUESTS = 26  # product-list requests per run
_TOP_LEVEL = re.compile(r"^\d{3}$")
_PERIOD = re.compile(
    r"(?:период|валидн\w*)[^0-9]{0,30}\(?\s*(\d{1,2})\.(\d{1,2})\.?(\d{4})?\s*(?:г\.)?\s*[-–]\s*"
    r"(\d{1,2})\.(\d{1,2})\.(\d{4})"
)


def products_url(query: str | None = None, page: int = 0, page_size: int = PAGE_SIZE) -> str:
    url = (
        f"{OCC}/categories/allproducts/products/all?fields=FULL&pageSize={page_size}"
        f"&currentPage={page}&lang=bg&curr=EUR"
    )
    if query:
        url += "&query=" + quote(query, safe=":")
    return url


def parse_component(payload: str) -> dict[str, Any] | None:
    """Active-brochure component -> {'link', 'cover', 'description'}."""
    try:
        brochure = json.loads(payload).get("brochure") or {}
    except (json.JSONDecodeError, AttributeError):
        return None
    link = brochure.get("brochureLink")
    if not link:
        return None
    picture = brochure.get("pictureActive") or brochure.get("picture") or {}
    cover = picture.get("url")
    return {
        "link": link,
        "cover": f"{API}{cover}" if cover and cover.startswith("/") else cover,
        "description": brochure.get("description"),
    }


def brochure_slug(link: str) -> str:
    """'https://catalogs.mr-bricolage.bg/2026/catalog-14/' -> '2026-catalog-14'."""
    return "-".join(p for p in urlparse(link).path.split("/") if p) or "brochure"


def _static_settings(html: str) -> dict[str, Any] | None:
    marker = "window.staticSettings ="
    start = html.find(marker)
    if start < 0:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(html[start + len(marker) :].lstrip())
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def parse_period(texts: list[str]) -> tuple[date | None, date | None]:
    """Find '(01.10. - 21.10.2026 г.)' in the flipbook's page texts."""
    for text in reversed(texts):  # the terms sit on the last pages
        for match in _PERIOD.finditer(text or ""):
            d1, m1, y1, d2, m2, y2 = match.groups()
            end_year = int(y2)
            start_year = int(y1) if y1 else (end_year - 1 if int(m1) > int(m2) else end_year)
            try:
                return date(start_year, int(m1), int(d1)), date(end_year, int(m2), int(d2))
            except ValueError:
                continue
    return None, None


def parse_catalog(html: str, link: str, cover: str | None = None) -> BrochureItem | None:
    settings = _static_settings(html)
    if settings is None:
        return None
    valid_from, valid_to = parse_period(settings.get("pageTexts") or [])
    og = re.search(r'<meta property="og:image" content="([^"]+)"', html)
    pages = settings.get("pages") or []
    return BrochureItem(
        chain="mrbricolage",
        external_id=brochure_slug(link),
        title=f"Брошура Mr. Bricolage ({settings.get('name') or brochure_slug(link)})",
        url=settings.get("paperCompleteUrl") or link,
        cover_url=cover or (og.group(1) if og else None),
        page_count=len(pages) or None,
        valid_from=valid_from,
        valid_to=valid_to,
    )


def top_level_categories(payload: str) -> list[tuple[str, str, int]]:
    """(code, label, count) for the 3-digit top-level categories."""
    try:
        facets = json.loads(payload).get("facets") or []
    except (json.JSONDecodeError, AttributeError):
        return []
    out: list[tuple[str, str, int]] = []
    for facet in facets:
        if facet.get("code") != "category":
            continue
        for value in facet.get("values") or []:
            query = ((value.get("query") or {}).get("query") or {}).get("value") or ""
            code = query.rsplit(":", 1)[-1]
            if _TOP_LEVEL.match(code):
                out.append((code, (value.get("name") or "").strip(), int(value.get("count") or 0)))
    return out


def _percent(badge: str | None) -> float | None:
    match = re.search(r"(\d+(?:[.,]\d+)?)", badge or "")
    return float(match.group(1).replace(",", ".")) if match else None


def parse_products(
    payload: str,
    *,
    campaign: str,
    raw_category: str | None = None,
    valid_from: date | None = None,
    valid_to: date | None = None,
) -> tuple[list[PromoItem], dict[str, Any]]:
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return [], {}
    items: list[PromoItem] = []
    for product in data.get("products") or []:
        code = str(product.get("code") or "").strip()
        name = (product.get("name") or "").strip()
        if not code or not name:
            continue
        price = (product.get("price") or {}).get("value")
        strike = (product.get("strikePrice") or {}).get("value")
        old_price = float(strike) if isinstance(strike, int | float) else None
        if old_price is not None and isinstance(price, int | float) and old_price <= price:
            old_price = None
        image = next(
            (i.get("url") for i in product.get("images") or [] if i.get("format") == "product"),
            None,
        ) or next((i.get("url") for i in product.get("images") or []), None)
        path = product.get("url") or ""
        items.append(
            PromoItem(
                chain="mrbricolage",
                external_id=f"{code}:{campaign}",
                title=name,
                url=f"{SITE}{path}" if path.startswith("/") else None,
                image_url=f"{API}{image}" if image and image.startswith("/") else image,
                price=float(price) if isinstance(price, int | float) else None,
                old_price=old_price,
                currency=(product.get("price") or {}).get("currencyIso") or "EUR",
                discount_pct=None if old_price else _percent(product.get("promotionPercentBadge")),
                unit=(product.get("unit") or None),
                raw_category=raw_category,
                valid_from=valid_from,
                valid_to=valid_to,
                raw={"code": code, "badge": product.get("promotionPercentBadge")},
            )
        )
    return items, data.get("pagination") or {}


class MrBricolagePromoAdapter(ChainAdapter):
    spec = SourceSpec(
        slug="promo_mrbricolage",
        name="Mr. Bricolage offers",
        kind=SourceKind.CHAIN,
        base_url=SITE,
        schedule_minutes=360,
        rate_limit_rps=0.4,
        cache_ttl_seconds=3600,
        notes="OCC API: active-brochure CMS component + categories/allproducts "
        "(brochure products) per top-level category; iPaper flipbook for validity.",
    )
    chains = ("mrbricolage",)

    async def _json(self, url: str) -> str | None:
        headers = default_headers()
        headers["Accept"] = "application/json"
        res = await self.fetch(url, headers=headers)
        return res.text if res.ok else None

    async def _active(self) -> tuple[dict[str, Any] | None, BrochureItem | None]:
        payload = await self._json(COMPONENT_URL)
        component = parse_component(payload) if payload else None
        if component is None:
            return None, None
        res = await self.fetch(component["link"])
        brochure = parse_catalog(res.text, component["link"], component["cover"]) if res.ok else None
        return component, brochure

    async def promotions(self) -> AsyncIterator[PromoItem]:
        component, brochure = await self._active()
        campaign = brochure_slug(component["link"]) if component else "brochure"
        valid_from = brochure.valid_from if brochure else None
        valid_to = brochure.valid_to if brochure else None

        facets = await self._json(products_url(page_size=1))
        if facets is None:
            return
        categories = top_level_categories(facets) or [("", "", 0)]
        requests = 1
        seen: set[str] = set()
        for code, label, _count in categories:
            # Relevance order is unstable across pages (page 2 repeats page-1
            # items); price-asc pages cleanly.
            query = f":price-asc:category:{code}" if code else ":price-asc"
            page, pages = 0, 1
            while page < pages and requests < MAX_REQUESTS:
                payload = await self._json(products_url(query, page))
                requests += 1
                if payload is None:
                    break
                items, pagination = parse_products(
                    payload,
                    campaign=campaign,
                    raw_category=label or None,
                    valid_from=valid_from,
                    valid_to=valid_to,
                )
                pages = int(pagination.get("totalPages") or 0)
                for item in items:
                    if item.external_id not in seen:
                        seen.add(item.external_id)
                        yield item
                page += 1
        if not seen:
            self.degraded = True
        elif requests >= MAX_REQUESTS:
            logger.info("mrbricolage: request cap reached after {} items", len(seen))

    async def brochures(self) -> AsyncIterator[BrochureItem]:
        component, brochure = await self._active()
        if component is None:
            self.degraded = True
            return
        yield brochure or BrochureItem(
            chain="mrbricolage",
            external_id=brochure_slug(component["link"]),
            title="Брошура Mr. Bricolage",
            url=component["link"],
            cover_url=component["cover"],
        )
