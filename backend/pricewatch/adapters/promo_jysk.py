"""JYSK Bulgaria offers and brochures.

Verified against the live site, 2026-10:

* ``/campaigns`` ("Акция") is a Drupal page whose product grid is rendered by
  React from ``GET /api/search``. The page embeds the grid's preset as
  ``product_list_with_filters`` with ``field_offer: "1"``; the equivalent query is

      /api/search?allow_empty_query=true&type=product&query=
                 &facets=field_offer&filters={"field_offer":true}&page=N

  ``filters`` must be a JSON string and ``facets`` must be present (without it
  Varnish answers 503). 36 products per page, ``page`` is 1-based, and a page
  past the end returns ``data: []``. ~680 offers / 19 pages at the time of
  writing.
* Each product carries ``price.value`` (offer, e.g. "13,50 €"), ``price.beforePrice``
  (regular, "34,99 € /бр."), ``discount`` (%), and ``campaignInfo`` with
  ``campaignPriceStartDate``/``campaignPriceEndDate`` ("2026/10/26 23:59:00").
  Prices are EUR only.
* ``/campaign`` ("Брошури") embeds a ``CampaignPapers`` React component whose
  props list the current iPaper flipbooks (``view_list``: title, link, cover).

``/izgodna-cena`` is JYSK's everyday-low-price range and ``/outlet`` is clearance;
neither is a time-limited campaign, so they are not crawled.
"""

from __future__ import annotations

import html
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
from pricewatch.scraping import parse as P

BASE = "https://jysk.bg"
CHAIN = "jysk"
MAX_PAGES = 20  # 36 per page; the whole offer list is ~19 pages

# First URL path segment -> the site's top-level department label (main menu).
DEPARTMENTS: dict[str, str] = {
    "spalnya": "Спалня",
    "banya": "Баня",
    "dnevna": "Дневна",
    "domashni-potrebi": "Домашни потреби",
    "gradina": "Градина",
    "koridor": "Коридор",
    "ofis": "Офис",
    "skhranenie": "Съхранение",
    "trapezariya": "Трапезария",
    "za-prozoreca": "За прозореца",
    "koleda": "Коледа",
}


def search_url(page: int) -> str:
    params = {
        "allow_empty_query": "true",
        "type": "product",
        "query": "",
        "facets": "field_offer",
        "filters": json.dumps({"field_offer": True}),
        "page": page,
    }
    return f"{BASE}/api/search?{urlencode(params)}"


def _date(raw: Any) -> date | None:
    if not raw:
        return None
    try:
        return datetime.strptime(str(raw).strip()[:10], "%Y/%m/%d").date()
    except ValueError:
        return None


def _amount(raw: Any) -> float | None:
    # "34,99 € /бр." - drop the unit so it cannot confuse the parser.
    if isinstance(raw, str):
        raw = raw.split("/")[0]
    return (P.parse_price(raw, "EUR")[0] or None) if isinstance(raw, str | int | float) else None


def parse_offers(payload: dict[str, Any]) -> list[PromoItem]:
    items: list[PromoItem] = []
    for product in payload.get("data") or []:
        if not isinstance(product, dict):
            continue
        title = (product.get("title") or "").strip()
        article = str(product.get("wssId") or product.get("fek") or product.get("id") or "")
        if not title or not article:
            continue
        price_info = product.get("price") or {}
        price = _amount(price_info.get("minSinglePrice")) or _amount(price_info.get("value"))
        old_price = _amount(price_info.get("beforePrice"))
        if old_price is not None and price is not None and old_price <= price:
            old_price = None

        campaign = product.get("campaignInfo") or {}
        valid_from = _date(campaign.get("campaignPriceStartDate"))
        valid_to = _date(campaign.get("campaignPriceEndDate"))

        path = product.get("url") or product.get("link") or ""
        segment = path.strip("/").split("/", 1)[0] if path else ""
        unit = (price_info.get("unit") or "").strip().lstrip("/").strip() or None
        discount = product.get("discount")

        items.append(
            PromoItem(
                chain=CHAIN,
                # Article numbers recur across campaigns; the end date pins the campaign.
                external_id=f"{article}-{valid_to:%Y%m%d}" if valid_to else article,
                title=title,
                url=P.absolute_url(BASE, path) if path else None,
                image_url=product.get("image") or None,
                price=price,
                old_price=old_price,
                currency="EUR",
                discount_pct=float(discount) if discount and old_price is None else None,
                unit=unit,
                brand=product.get("brand") or None,
                raw_category=DEPARTMENTS.get(segment, segment or None),
                valid_from=valid_from,
                valid_to=valid_to,
                raw={"id": product.get("id"), "article": article, "discount": discount},
            )
        )
    return items


def parse_brochures(page_html: str) -> list[BrochureItem]:
    tree = HTMLParser(page_html)
    out: list[BrochureItem] = []
    for node in tree.css('[data-jysk-react-component="CampaignPapers"]'):
        try:
            props = json.loads(
                html.unescape(node.attributes.get("data-jysk-react-properties") or "")
            )
        except json.JSONDecodeError:
            continue
        for paper in props.get("view_list") or []:
            link = paper.get("field_link_uri")
            if not link:
                continue
            match = re.search(r"/CampaignPaper/([0-9a-f_]+)", link, re.I)
            out.append(
                BrochureItem(
                    chain=CHAIN,
                    external_id=match.group(1) if match else P.canonical_url(link),
                    title=(paper.get("title") or "JYSK брошура").strip(),
                    url=link,
                    cover_url=paper.get("image_url") or None,
                )
            )
    return out


class JyskPromoAdapter(ChainAdapter):
    spec = SourceSpec(
        country="BG",
        slug="promo_jysk",
        name="JYSK offers",
        kind=SourceKind.CHAIN,
        base_url=BASE,
        schedule_minutes=360,
        rate_limit_rps=0.5,
        cache_ttl_seconds=3600,
        notes="Offers from the /api/search JSON behind /campaigns (field_offer); "
        "brochures from the iPaper list on /campaign. ~20 requests per run.",
    )
    chains = (CHAIN,)

    async def promotions(self) -> AsyncIterator[PromoItem]:
        seen: set[str] = set()
        for page in range(1, MAX_PAGES + 1):
            result = await self.fetch(search_url(page))
            if not result.ok:
                logger.warning("JYSK offers page {} failed: {}", page, result.status)
                if page == 1:
                    self.degraded = True
                return
            try:
                payload = result.json()
            except ValueError:
                self.degraded = True
                return
            items = parse_offers(payload)
            if page == 1 and not items and payload.get("totalCount"):
                self.degraded = True
            for item in items:
                if item.external_id not in seen:
                    seen.add(item.external_id)
                    yield item
            if not items or page >= int(payload.get("totalPages") or 0):
                return

    async def brochures(self) -> AsyncIterator[BrochureItem]:
        result = await self.fetch(f"{BASE}/campaign")
        if not result.ok:
            return
        items = parse_brochures(result.text)
        if not items:
            self.degraded = True
        for item in items:
            yield item
