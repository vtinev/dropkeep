"""Lidl Bulgaria weekly offers and brochures (verified against lidl.bg, 2026-10).

Offers
    The home page links every live campaign as ``/c/<slug>/a<id>`` ("Акция",
    "Lidl Plus промоции", "Сваляме цените", brand weeks such as PARKSIDE or
    LIVARNO, "от понеделник/четвъртък" themes). Each campaign page is fully
    server-rendered, with no pagination, and every product tile carries its
    whole record as JSON in a ``data-grid-data`` attribute: price, old price,
    packaging, the Lidl Plus price, the in-store date window (``storeStartDate``
    / ``storeEndDate``, epoch seconds), brand, image and Lidl's own category path.
    That JSON is what the site's frontend renders from, so it is far steadier
    than the tile markup. A product shows up on several campaign pages, so items
    are de-duplicated by product and start date.

    Prices are EUR (``currencyCode``); the BGN figure is display-only and not in
    the JSON. A Lidl Plus offer has no public ``price.price``; its price sits
    under ``lidlPlus[0].price`` instead.

Brochures
    ``/c/broshura/s10020060`` lists the current flyers (``a.flyer`` tiles). Each
    one is then looked up in the Schwarz leaflet service that the viewer itself
    calls, ``endpoints.leaflets.schwarz/v4/flyer?flyer_identifier=<slug>&region_id=0``,
    which returns the PDF URL, the page list and ISO offer dates. Kaufland runs on
    the same service, so `parse_schwarz_flyer` is shared with ``promo_kaufland``.

Brochure products
    Many brochure offers (bakery, dairy, fruit, the "Сваляме цените" range) are
    never on the campaign pages. The flyer PDFs have a text layer, so the
    brochure extractor reads them with `_lidl_brochure` (no model needed) and
    leaves out products the web already lists: same article number (``nat`` on
    the web, "№ 524674" in print) or same title and price.

A run costs 1 (home) + ~18 (campaigns) + 1 (brochure list) + ~3 (flyer API)
requests.
"""

from __future__ import annotations

import html as html_lib
import json
import re
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import quote, urljoin, urlparse

from loguru import logger
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from pricewatch.adapters import _lidl_brochure
from pricewatch.adapters._dates import SOFIA, date_range, iso_day
from pricewatch.adapters._promo import ChainAdapter
from pricewatch.adapters.base import SourceSpec
from pricewatch.core.enums import SourceKind
from pricewatch.promos.schemas import BrochureItem, PromoItem
from pricewatch.scraping import parse as P

BASE = "https://www.lidl.bg"
BROCHURES_URL = f"{BASE}/c/broshura/s10020060"
SCHWARZ_FLYER_API = "https://endpoints.leaflets.schwarz/v4/flyer"
CHAIN = "lidl"
LOYALTY = "Lidl Plus"
# Safety cap: the home page links ~18 campaigns; a sudden flood means the link
# pattern started matching something else.
MAX_CAMPAIGNS = 40

# "/c/<slug>/a<id>", and "/c/store/<slug>/a<id>" for fruit and vegetables.
_CAMPAIGN_RE = re.compile(r"^(?:https://www\.lidl\.bg)?/c/(?:[^/?#]+/){0,2}a(\d+)(?:[?#]|$)")


# --------------------------------------------------------------------------
# Shared helpers (also used by promo_kaufland)
# --------------------------------------------------------------------------


def flyer_identifier(viewer_url: str) -> tuple[str, str] | None:
    """Viewer URL -> (flyer_identifier, region_id) for the Schwarz flyer API.

    Lidl:     https://www.lidl.bg/l/bg/broshura/<identifier>/ar/0
    Kaufland: https://leaflets.kaufland.com/bg-BG/<identifier>/ar/1000
    """
    parts = [p for p in urlparse(viewer_url).path.split("/") if p]
    if "ar" not in parts:
        return None
    i = parts.index("ar")
    if i < 1 or i + 1 >= len(parts):
        return None
    return parts[i - 1], parts[i + 1]


def schwarz_flyer_url(identifier: str, region_id: str) -> str:
    return (
        f"{SCHWARZ_FLYER_API}?flyer_identifier={quote(identifier, safe='')}"
        f"&region_id={quote(region_id, safe='')}"
    )


def parse_schwarz_flyer(payload: dict[str, Any]) -> dict[str, Any] | None:
    """The fields of a Schwarz v4 ``flyer`` response that a BrochureItem needs."""
    flyer = payload.get("flyer") if isinstance(payload, dict) else None
    if not isinstance(flyer, dict) or not payload.get("success", True):
        return None
    pages = flyer.get("pages")
    return {
        "id": flyer.get("id"),
        "name": P.clean_text(flyer.get("name")),
        "title": P.clean_text(flyer.get("title")),
        "pdf_url": flyer.get("pdfUrl") or flyer.get("hiResPdfUrl"),
        "cover_url": flyer.get("thumbnailUrl") or flyer.get("publicThumbnail"),
        "url": flyer.get("flyerUrlAbsolute"),
        "page_count": len(pages) if isinstance(pages, list) and pages else None,
        "valid_from": iso_day(flyer.get("offerStartDate") or flyer.get("startDate")),
        "valid_to": iso_day(flyer.get("offerEndDate") or flyer.get("endDate")),
    }


# --------------------------------------------------------------------------
# Offers
# --------------------------------------------------------------------------
def parse_campaign_links(html: str) -> list[str]:
    """Absolute URLs of the campaign (``/c/.../a<id>``) pages linked from `html`."""
    seen: dict[str, str] = {}
    for a in HTMLParser(html).css("a[href]"):
        href = (a.attributes.get("href") or "").strip()
        m = _CAMPAIGN_RE.match(href)
        if m and m.group(1) not in seen:
            seen[m.group(1)] = urljoin(BASE, href.split("#")[0])
    return list(seen.values())


def _epoch_date(raw: Any) -> date | None:
    if not isinstance(raw, int | float) or raw <= 0:
        return None
    return datetime.fromtimestamp(raw, UTC).astimezone(SOFIA).date()


def _raw_category(data: dict[str, Any]) -> str | None:
    """Lidl's category path minus its root, e.g. 'Месо и птиче месо / Свинско месо'."""
    path = (data.get("keyfacts") or {}).get("wonCategoryPrimary") or ""
    parts = [p.strip() for p in path.split("/") if p.strip()]
    if parts and parts[0] == "Светове на нуждата":
        parts = parts[1:]
    if parts:
        return " / ".join(parts[-2:])
    return P.clean_text(data.get("category"))


_PLAIN_DISCOUNT_RE = re.compile(r"^(-?\d+\s*%(\s*по-евтино)?|акция)$", re.I)


def _discount_note(text: Any) -> str | None:
    """Keep conditions such as '-60% на всеки втори'; drop bare '-35%' / 'Акция'
    since the price pair already says that."""
    note = P.clean_text(text) if isinstance(text, str) else None
    return None if not note or _PLAIN_DISCOUNT_RE.match(note) else note


def _price_block(data: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """(price dict, loyalty programme) - the public price, else the Lidl Plus one."""
    price = data.get("price") or {}
    if isinstance(price.get("price"), int | float):
        return price, None
    for lp in data.get("lidlPlus") or []:
        lp_price = (lp or {}).get("price") or {}
        if isinstance(lp_price.get("price"), int | float):
            return lp_price, LOYALTY
    return price, None


def parse_grid_item(data: dict[str, Any]) -> PromoItem | None:
    product_id = data.get("productId") or data.get("itemId")
    title = P.clean_text(data.get("fullTitle") or data.get("title"))
    if not product_id or not title:
        return None

    price_info, loyalty = _price_block(data)
    price = price_info.get("price") if isinstance(price_info.get("price"), int | float) else None
    old = price_info.get("oldPrice")
    discount = price_info.get("discount") or {}
    if not (isinstance(old, int | float) and old > 0):
        old = discount.get("deletedPrice")
    old_price = float(old) if isinstance(old, int | float) and old > 0 else None
    if old_price is not None and price is not None and old_price <= price:
        old_price = None
    discount_pct = None
    if old_price is None and isinstance(discount.get("percentageDiscount"), int | float):
        discount_pct = float(discount["percentageDiscount"])

    stock = data.get("stockAvailability") or {}
    window = next(iter(stock.get("badgeInfoV2") or []), {}) or {}
    valid_from = _epoch_date(data.get("storeStartDate")) or _epoch_date(window.get("validFrom"))
    valid_to = _epoch_date(data.get("storeEndDate")) or _epoch_date(window.get("validUntil"))

    notes = [
        P.clean_text((price_info.get("basePrice") or {}).get("text")),  # "цена за втория продукт"
        _discount_note(discount.get("discountText")),
        P.clean_text(
            re.sub(
                r"<[^>]+>",
                " ",
                html_lib.unescape((data.get("keyfacts") or {}).get("description") or ""),
            )
        ),
    ]
    brand = data.get("brand") or {}
    href = data.get("canonicalUrl") or data.get("canonicalPath")
    currency = (data.get("price") or {}).get("currencyCode") or "EUR"
    start_key = valid_from.strftime("%Y%m%d") if valid_from else "na"

    return PromoItem(
        chain=CHAIN,
        external_id=f"{product_id}-{start_key}",
        title=title,
        url=urljoin(BASE, href) if href else None,
        image_url=data.get("image") or next(iter(data.get("imageList") or []), None),
        price=float(price) if price is not None else None,
        old_price=old_price,
        currency=currency,
        discount_pct=discount_pct,
        unit=P.clean_text((price_info.get("packaging") or {}).get("text")),
        brand=P.clean_text(brand.get("name")) if brand.get("showBrand", True) else None,
        description=" · ".join(n for n in notes if n) or None,
        raw_category=_raw_category(data),
        loyalty=loyalty,
        valid_from=valid_from,
        valid_to=valid_to,
        raw={
            "product_id": product_id,
            "campaign": data.get("listName"),
            "campaign_id": data.get("listId"),
            "discount_text": discount.get("discountText"),
            "lidl_category": data.get("category"),
            # The article number printed in the brochure ("№ 524674").
            "articles": [str(data["nat"]).lstrip("0")] if data.get("nat") else [],
        },
    )


def parse_campaign(html: str) -> list[PromoItem]:
    items: list[PromoItem] = []
    for node in HTMLParser(html).css("[data-grid-data]"):
        try:
            data = json.loads(node.attributes.get("data-grid-data") or "")
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        try:
            item = parse_grid_item(data)
        except Exception as exc:  # noqa: BLE001 - one odd tile must not sink the page
            logger.warning("Lidl tile {} skipped: {}", data.get("productId"), exc)
            continue
        if item:
            items.append(item)
    return items


# --------------------------------------------------------------------------
# Brochures
# --------------------------------------------------------------------------
def parse_brochure_overview(html: str, today: date | None = None) -> list[BrochureItem]:
    out: list[BrochureItem] = []
    for a in HTMLParser(html).css("a.flyer[href]"):
        href = urljoin(BASE, a.attributes.get("href") or "")
        flyer_id = a.attributes.get("data-track-id") or (a.attributes.get("id") or "").removeprefix(
            "flyer-"
        )
        name = P.select_text(a, ".flyer__name")
        title = P.select_text(a, ".flyer__title") or name
        if not href or not title:
            continue
        valid_from, valid_to = date_range(name, today)
        if name and name != title and not valid_from:
            title = f"{title}: {name}"  # the "name" line is a subtitle, not dates
        out.append(
            BrochureItem(
                chain=CHAIN,
                external_id=flyer_id or (flyer_identifier(href) or (href, ""))[0],
                title=title,
                url=href,
                cover_url=P.select_attr(a, "img", "src") or None,
                valid_from=valid_from,
                valid_to=valid_to,
            )
        )
    return out


def merge_flyer(item: BrochureItem, flyer: dict[str, Any] | None) -> BrochureItem:
    """Fill a listing-page brochure with what the Schwarz API knows."""
    if not flyer:
        return item
    return item.model_copy(
        update={
            "pdf_url": flyer.get("pdf_url") or item.pdf_url,
            "page_count": flyer.get("page_count") or item.page_count,
            "cover_url": item.cover_url or flyer.get("cover_url"),
            "valid_from": flyer.get("valid_from") or item.valid_from,
            "valid_to": flyer.get("valid_to") or item.valid_to,
        }
    )


# --------------------------------------------------------------------------
# Adapter
# --------------------------------------------------------------------------
class LidlPromoAdapter(ChainAdapter):
    spec = SourceSpec(
        country="BG",
        slug="promo_lidl",
        name="Lidl offers",
        kind=SourceKind.CHAIN,
        base_url=BASE,
        schedule_minutes=360,
        rate_limit_rps=0.4,
        cache_ttl_seconds=3600,
        notes=(
            "lidl.bg campaign pages (/c/.../a<id>, product JSON in data-grid-data) "
            "+ brochures via the Schwarz leaflet API. ~23 requests per run."
        ),
    )
    chains = (CHAIN,)
    # The flyers have a text layer: products are read from it, no model needed.
    extract_brochure_items = True
    brochure_reader = "text"

    def brochure_text_items(self, brochure: Any, pdf: bytes) -> tuple[list[PromoItem], int]:
        pages = _lidl_brochure.pdf_pages(pdf)
        items = _lidl_brochure.brochure_items(
            pages,
            chain=brochure.chain,
            brochure_key=brochure.external_id.removeprefix(f"{brochure.chain}:"),
            brochure_id=brochure.id,
            url=brochure.url,
            valid_from=brochure.valid_from,
            valid_to=brochure.valid_to,
        )
        return items, len(pages)

    async def promotions(self) -> AsyncIterator[PromoItem]:
        home = await self.fetch(BASE + "/")
        if not home.ok:
            logger.warning("Lidl home page failed: {} {}", home.status, home.error)
            return
        links = parse_campaign_links(home.text)[:MAX_CAMPAIGNS]
        if not links:
            self.degraded = True
            logger.warning("Lidl home page loaded but no campaign links were found")
            return

        seen: set[str] = set()
        loaded = 0
        for url in links:
            res = await self.fetch(url, referer=BASE + "/")
            if not res.ok:
                logger.info("Lidl campaign {} failed: {} {}", url, res.status, res.error)
                continue
            loaded += 1
            for item in parse_campaign(res.text):
                if item.external_id in seen:
                    continue
                seen.add(item.external_id)
                yield item
        if loaded and not seen:
            self.degraded = True
            logger.warning("Lidl: {} campaign pages loaded, no products parsed", loaded)

    async def brochures(self) -> AsyncIterator[BrochureItem]:
        res = await self.fetch(BROCHURES_URL)
        if not res.ok:
            logger.warning("Lidl brochure list failed: {} {}", res.status, res.error)
            return
        items = parse_brochure_overview(res.text)
        if not items:
            self.degraded = True
            logger.warning("Lidl brochure page loaded but no flyers were found")
            return
        for item in items:
            yield merge_flyer(item, await self._flyer(item.url))

    async def _flyer(self, viewer_url: str) -> dict[str, Any] | None:
        ident = flyer_identifier(viewer_url)
        if not ident:
            return None
        res = await self.fetch(schwarz_flyer_url(*ident))
        if not res.ok:
            logger.info("Schwarz flyer API failed for {}: {}", ident[0], res.status)
            return None
        try:
            return parse_schwarz_flyer(res.json())
        except ValueError:
            return None
