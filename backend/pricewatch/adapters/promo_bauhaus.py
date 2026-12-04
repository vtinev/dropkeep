"""BAUHAUS Bulgaria offers and brochure.

Verified against the live site, 2026-10 (bauhaus.bg; www. redirects there):

* Prices are EUR only. The shop is server-rendered HTML; every page embeds the
  category tree as ``category_data = {"nil": [top-level categories], ...}``.
* Two promotional sets exist:
  - the "Разпродажба" (clearance) category ``/razprodazhba/c/954`` where cards
    show a struck-through ``.scratched-price`` (regular) next to the offer;
  - products flagged "от брошурата" (in the current brochure). Listings filter
    them with the path suffix ``/filter/in_brochure/1``, but only inside a
    category, so each top-level category is queried once. Brochure prices are
    shown without a regular price.
* Listing pagination is cumulative: ``.../filter/page/N`` returns items 1..N*36
  in one response, and the "show more" form (``#next_page_input``) disappears
  once everything is shown. So one request per listing is enough.
* The brochure is a Publitas flipbook. ``view.publitas.com/bauhaus-bulgaria``
  redirects to the current publication, whose page embeds ``var data = {...}``
  (id, title "BAUHAUS България - 08.10.2026 - 21.10.2026", numPages, cover).
  No PDF download is offered (``downloadPdfUrl`` is null).

Requests per run: 1 clearance + ~15 categories + 1 Publitas = ~17.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from datetime import date, datetime
from typing import Any

from loguru import logger
from selectolax.lexbor import LexborHTMLParser as HTMLParser
from selectolax.lexbor import LexborNode as Node

from pricewatch.adapters._promo import ChainAdapter
from pricewatch.adapters.base import SourceSpec
from pricewatch.core.enums import SourceKind
from pricewatch.promos.schemas import BrochureItem, PromoItem
from pricewatch.scraping import parse as P

BASE = "https://bauhaus.bg"
CHAIN = "bauhaus"
PUBLITAS_GROUP = "https://view.publitas.com/bauhaus-bulgaria"
PUBLITAS_BASE = "https://view.publitas.com"
SALE_PATH = "/razprodazhba/c/954"
SALE_ID = 954
ALL_PAGES = 30  # cumulative page size 36 -> up to 1080 items in one response

# Used only when the embedded category tree cannot be read.
FALLBACK_TOP_CATEGORIES: list[dict[str, Any]] = [
    {"id": 248, "name": "Градина и Свободно време", "url": "/gradina-i-svobodno-vreme/c/248"},
    {"id": 364, "name": "Баня, Санитария и ВиК", "url": "/banya-sanitariya-i-vik/c/364"},
    {"id": 721, "name": "Кухня", "url": "/kuhnya/c/721"},
    {"id": 699, "name": "Железария", "url": "/zhelezariya/c/699"},
    {"id": 233, "name": "Инструменти и Машини", "url": "/instrumenti-i-mashini/c/233"},
    {
        "id": 541,
        "name": "Електроинсталации и Осветление",
        "url": "/elektroinstalacii-i-osvetlenie/c/541",
    },
    {"id": 617, "name": "Отопление и Климатизация", "url": "/otoplenie-i-klimatizaciya/c/617"},
    {"id": 624, "name": "Подови настилки", "url": "/podovi-nastilki/c/624"},
    {"id": 1184, "name": "Плочки", "url": "/plochki/c/1184"},
    {"id": 639, "name": "Бои, Лакове и Тапети", "url": "/boi-lakove-i-tapeti/c/639"},
    {
        "id": 889,
        "name": "Почистване и Домашни потреби",
        "url": "/pochistvane-i-domashni-potrebi/c/889",
    },
    {"id": 1201, "name": "Интериор и Декорация", "url": "/interior-i-dekoraciya/c/1201"},
    {"id": 283, "name": "Прозорци, Врати и Стълби", "url": "/prozorci-vrati-i-stalbi/c/283"},
    {"id": 297, "name": "Строителни материали", "url": "/stroitelni-materiali/c/297"},
    {"id": 700, "name": "Авто и Вело", "url": "/avto-i-velo/c/700"},
]

_DATES = re.compile(r"(\d{2})[.-](\d{2})[.-](\d{4})")
_PRODUCT_ID = re.compile(r"product-container-(\d+)")


# --------------------------------------------------------------------------
# Pure parsers
# --------------------------------------------------------------------------
def listing_url(category_path: str, *, in_brochure: bool) -> str:
    suffix = "/in_brochure/1" if in_brochure else ""
    return f"{BASE}{category_path}/filter{suffix}/page/{ALL_PAGES}"


def parse_top_categories(page_html: str) -> list[dict[str, Any]]:
    """Top-level categories from the ``category_data`` tree in any shop page."""
    marker = page_html.find("category_data = ")
    if marker < 0:
        return []
    try:
        tree, _ = json.JSONDecoder().raw_decode(page_html[marker + len("category_data = ") :])
    except json.JSONDecodeError:
        return []
    tops = tree.get("nil") if isinstance(tree, dict) else None
    return [
        {"id": c["id"], "name": str(c.get("name") or "").strip(), "url": c["url"]}
        for c in tops or []
        if isinstance(c, dict) and c.get("id") and c.get("url")
    ]


def _price_text(node: Node | None) -> float | None:
    if node is None:
        return None
    text = re.sub(r"\s+", "", node.text(deep=True))
    text = text.replace(",-", ",00")  # "150,-€" is a whole-euro price
    amount, _ = P.parse_price(text, "EUR")
    return amount or None


def parse_listing(
    page_html: str,
    *,
    source: str,
    category: str | None = None,
    valid_from: date | None = None,
    valid_to: date | None = None,
) -> tuple[list[PromoItem], bool]:
    """Product cards of a listing page -> (items, truncated).

    ``source`` is "sale" or "brochure". ``truncated`` is True when the page
    still offers "show more", i.e. the cumulative page did not cover it all.
    """
    tree = HTMLParser(page_html)
    items: list[PromoItem] = []
    seen: set[str] = set()
    for card in tree.css("div.product_holder"):
        match = _PRODUCT_ID.search(card.attributes.get("class") or "")
        link = card.css_first("a.product-name")
        if match is None or link is None:
            continue
        product_id = match.group(1)
        title = P.text_of(link)
        if not title or product_id in seen:
            continue
        seen.add(product_id)

        price_box = card.css_first(".product-price")
        old_price = _price_text(card.css_first(".scratched-price"))
        price = (
            _price_text(card.css_first("tr.not-scratched-price"))
            if old_price
            else _price_text(price_box)
        )

        compare = card.css_first("[data-type]")
        img = card.css_first(".product-img-container img")
        in_brochure = card.css_first(".in_brochure_badge") is not None
        dated = source == "brochure" or in_brochure
        until = valid_to if dated else None
        items.append(
            PromoItem(
                chain=CHAIN,
                # Clearance has no campaign; brochure items recur across brochures.
                external_id=f"{product_id}-{until:%Y%m%d}" if until else product_id,
                title=title,
                url=P.absolute_url(BASE, link.attributes.get("href")),
                image_url=P.absolute_url(BASE, img.attributes.get("src")) if img else None,
                price=price,
                old_price=old_price,
                currency="EUR",
                description=P.select_text(card, "p.product_grid_2_line_text") or None,
                raw_category=(compare.attributes.get("data-type") if compare else None) or category,
                valid_from=valid_from if dated else None,
                valid_to=until,
                raw={"id": product_id, "source": source, "in_brochure": in_brochure},
            )
        )
    truncated = tree.css_first("#next_page_input") is not None
    return items, truncated


def _ddmmyyyy(day: str, month: str, year: str) -> date | None:
    try:
        return datetime(int(year), int(month), int(day)).date()
    except ValueError:
        return None


def brochure_dates(text: str) -> tuple[date | None, date | None]:
    found = [_ddmmyyyy(*m) for m in _DATES.findall(text or "")]
    found = [d for d in found if d]
    if not found:
        return None, None
    return found[0], (found[1] if len(found) > 1 else None)


def parse_publitas(page_html: str) -> BrochureItem | None:
    """The current publication from a Publitas reader page (``var data = {...}``)."""
    marker = page_html.find("var data =")
    if marker < 0:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(page_html[marker + len("var data =") :].lstrip())
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or not data.get("id"):
        return None
    config = data.get("config") or {}
    slug = data.get("slug") or ""
    title = config.get("publicationTitle") or data.get("groupTitle") or "BAUHAUS брошура"
    url = config.get("canonicalUrl") or f"{PUBLITAS_GROUP}/{slug}/"
    valid_from, valid_to = brochure_dates(config.get("publicationOriginalTitle") or title)
    if valid_from is None:
        valid_from, valid_to = brochure_dates(slug)
    covers = data.get("coverScreenshot") or {}
    cover = covers.get("at600") or covers.get("at800") or next(iter(covers.values()), None)
    pages = data.get("numPages")
    return BrochureItem(
        chain=CHAIN,
        external_id=str(data["id"]),
        title=str(title),
        url=url,
        pdf_url=P.absolute_url(PUBLITAS_BASE, config.get("downloadPdfUrl")),
        cover_url=P.absolute_url(PUBLITAS_BASE, cover) if cover else None,
        page_count=int(pages) if isinstance(pages, int) else None,
        valid_from=valid_from,
        valid_to=valid_to,
    )


# --------------------------------------------------------------------------
# Adapter
# --------------------------------------------------------------------------
class BauhausPromoAdapter(ChainAdapter):
    spec = SourceSpec(
        country="BG",
        slug="promo_bauhaus",
        name="BAUHAUS offers",
        kind=SourceKind.CHAIN,
        base_url=BASE,
        schedule_minutes=360,
        rate_limit_rps=0.4,
        cache_ttl_seconds=3600,
        notes="Clearance category (struck-through prices) plus 'от брошурата' products "
        "per top-level category; brochure from Publitas. ~17 requests per run.",
    )
    chains = (CHAIN,)

    async def _current_brochure(self) -> BrochureItem | None:
        result = await self.fetch(PUBLITAS_GROUP)
        if not result.ok:
            logger.warning("BAUHAUS Publitas fetch failed: {}", result.status)
            return None
        return parse_publitas(result.text)

    async def promotions(self) -> AsyncIterator[PromoItem]:
        seen: set[str] = set()
        brochure = await self._current_brochure()
        valid_from = brochure.valid_from if brochure else None
        valid_to = brochure.valid_to if brochure else None

        sale = await self.fetch(listing_url(SALE_PATH, in_brochure=False))
        categories: list[dict[str, Any]] = []
        if sale.ok:
            categories = parse_top_categories(sale.text)
            items, truncated = parse_listing(
                sale.text, source="sale", valid_from=valid_from, valid_to=valid_to
            )
            if not items:
                self.degraded = True
            if truncated:
                logger.info("BAUHAUS clearance list truncated at {} items", len(items))
            for item in items:
                seen.add(item.raw["id"])
                yield item
        else:
            logger.warning("BAUHAUS clearance page failed: {}", sale.status)
        if not categories:
            categories = FALLBACK_TOP_CATEGORIES

        found = 0
        for category in categories:
            if category["id"] == SALE_ID:
                continue
            result = await self.fetch(listing_url(category["url"], in_brochure=True))
            if not result.ok:
                continue
            items, _ = parse_listing(
                result.text,
                source="brochure",
                category=category["name"],
                valid_from=valid_from,
                valid_to=valid_to,
            )
            for item in items:
                if item.raw["id"] in seen:
                    continue
                seen.add(item.raw["id"])
                found += 1
                yield item
        if found == 0:
            self.degraded = True

    async def brochures(self) -> AsyncIterator[BrochureItem]:
        brochure = await self._current_brochure()
        if brochure is None:
            self.degraded = True
            return
        yield brochure
