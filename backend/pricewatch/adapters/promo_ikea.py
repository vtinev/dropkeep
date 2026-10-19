"""IKEA Bulgaria offers and brochures (server-rendered HTML, verified 2026-10).

ikea.bg is the Atcom-built franchise site (same platform as ikea.gr), not
ikea.com, so the ikea.com search/listing JSON APIs do not apply. What it does:

* ``/offers/`` is a grid of campaign cards (``div.at-card`` with an
  ``a.content-card__title``). Only cards that link under ``/offers/<slug>`` are
  product campaigns; the others are contests and financing banners.
* A campaign page (and ``/last-chance-products``) is a product list, 12 tiles
  per page and no page-size parameter. The default sort is "На промоция", so
  discounted tiles come first. Further pages come from the list's own
  infinite-scroll endpoint: the ``data-plugin-InfiniteScrollWithButton`` JSON
  gives ``Url`` (``/offers/<slug>/?$component=Main[1]``) and the plugin adds
  ``endlessajax=true&pg=N``. That fragment is ~185 KB against 1.7 MB for the
  full page.
* Each ``div.at-product-tile[data-product=<sku>]`` holds the current price in
  ``.price-module__current-price[data-price-container]`` (JSON, EUR). The
  regular price is either a strike-through ``.price-module__comparison-price``
  ("Αρχική τιμή", a Greek label left over from the platform) or, for
  IKEA Family prices (``price-module--family``), the
  ``.price-module__addon`` "Стандартна цена". ``data-plugin-GTMManager`` carries
  the category path (``item_category`` .. ``item_category3``).
* Some campaigns ("Активни навън", the restaurant offer) list products at
  regular prices or none at all. Only tiles with a stated regular price above
  the current one are yielded, and a campaign stops paging when a page has no
  discounted tiles.
* The campaign's validity is in the page's ``.custom-html`` terms
  ("валидна от 16 октомври до 05 ноември 2026г.").
* Brochures are PDFs linked from ``/ikea-catalogue/`` cards
  ("Разгледай брошурата"). ``/ikea-catalogue/buying-guides/`` holds assembly
  and planning guides, which are not brochures, so it is not read.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from urllib.parse import urljoin, urlparse

from loguru import logger
from selectolax.parser import HTMLParser, Node

from pricewatch.adapters._promo import ChainAdapter
from pricewatch.adapters.base import SourceSpec
from pricewatch.core.enums import SourceKind
from pricewatch.promos.schemas import BrochureItem, PromoItem
from pricewatch.scraping import parse as P

BASE = "https://www.ikea.bg"
OFFERS_URL = f"{BASE}/offers/"
CATALOGUE_URL = f"{BASE}/ikea-catalogue/"
LAST_CHANCE_URL = f"{BASE}/last-chance-products"
CHAIN = "ikea"
LOYALTY = "IKEA Family"

# 12 tiles a page: 5 pages is the first 60 products of each campaign. With
# ~6 campaigns that is about 25 requests a run; MAX_REQUESTS is the hard stop.
PAGE_SIZE = 12
MAX_PAGES_PER_CAMPAIGN = 5
MAX_REQUESTS = 28

_MONTHS = {
    "януари": 1, "февруари": 2, "март": 3, "април": 4, "май": 5, "юни": 6,
    "юли": 7, "август": 8, "септември": 9, "октомври": 10, "ноември": 11,
    "декември": 12,
}
# "от 16 октомври до 05 ноември 2026г." / "за периода 15 октомври 2026 г. до 29 октомври 2026 г."
_RANGE = re.compile(
    r"(?:от|периода)\s+(\d{1,2})\s+([а-я]+)(?:\s+(\d{4}))?\s*(?:г\.?)?\s*(?:до|-|–)\s*"
    r"(\d{1,2})\s+([а-я]+)\s+(\d{4})",
    re.IGNORECASE,
)
_TOTAL = re.compile(r"(\d+)\s+от\s+(\d+)\s+продукта")
_WS = re.compile(r"\s+")


@dataclass(slots=True)
class Campaign:
    slug: str
    title: str
    url: str
    image_url: str | None = None


@dataclass(slots=True)
class ListingPage:
    items: list[PromoItem] = field(default_factory=list)
    tiles: int = 0  # product tiles on the page, discounted or not
    total: int | None = None  # "12 от 233 продукта" -> 233
    ajax_url: str | None = None  # infinite-scroll endpoint for further pages
    valid_from: date | None = None
    valid_to: date | None = None


LAST_CHANCE = Campaign(
    slug="last-chance-products", title="Последен шанс", url=LAST_CHANCE_URL
)


# --------------------------------------------------------------------------
# Pure parsing
# --------------------------------------------------------------------------
def _clean(text: str | None) -> str:
    return _WS.sub(" ", text or "").strip()


def _json_attr(node: Node | None, attr: str) -> Any:
    if node is None:
        return None
    raw = node.attributes.get(attr)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _price_of(node: Node | None) -> float | None:
    """EUR amount of a price span: its data-price-container JSON, else the
    screen-reader text ("339,15 €")."""
    if node is None:
        return None
    for holder in [node, *node.css("[data-price-container]")]:
        data = _json_attr(holder, "data-price-container")
        if isinstance(data, dict) and isinstance(data.get("Price"), int | float):
            return float(data["Price"])
    display = node.css_first("[price-display]")
    amount, _ = P.parse_price(_clean(display.text() if display else node.text()), "EUR")
    return amount


def _slug_of(url: str) -> str:
    return urlparse(url).path.rstrip("/").rsplit("/", 1)[-1]


def parse_validity(text: str) -> tuple[date | None, date | None]:
    match = _RANGE.search(text)
    if not match:
        return None, None
    d1, m1, y1, d2, m2, y2 = match.groups()
    mon1, mon2 = _MONTHS.get(m1.lower()), _MONTHS.get(m2.lower())
    if not mon1 or not mon2:
        return None, None
    end_year = int(y2)
    start_year = int(y1) if y1 else (end_year - 1 if mon1 > mon2 else end_year)
    try:
        return date(start_year, mon1, int(d1)), date(end_year, mon2, int(d2))
    except ValueError:
        return None, None


def parse_campaigns(html: str) -> list[Campaign]:
    """Product campaigns on the /offers/ index, in page order."""
    tree = HTMLParser(html)
    root = tree.css_first("main") or tree.body or tree.root
    out: list[Campaign] = []
    seen: set[str] = set()
    for card in root.css("div.at-card"):
        link = card.css_first("a.content-card__title") or card.css_first("a[href]")
        if link is None:
            continue
        url = P.absolute_url(BASE, link.attributes.get("href"))
        if not url or urlparse(url).netloc.removeprefix("www.") != "ikea.bg":
            continue
        path = urlparse(url).path.rstrip("/")
        if not path.startswith("/offers/") or path.count("/") != 2:
            continue
        slug = _slug_of(url)
        if slug in seen or slug == "expired":
            continue
        seen.add(slug)
        img = card.css_first("img")
        out.append(
            Campaign(
                slug=slug,
                title=_clean(link.text()),
                url=url,
                image_url=(img.attributes.get("src") or None) if img else None,
            )
        )
    return out


def _category_path(tile: Node) -> list[str]:
    gtm = _json_attr(tile, "data-plugin-gtmmanager")
    try:
        item = gtm["items"][0]["ecommerce"]["items"][0]
    except (TypeError, KeyError, IndexError):
        item = None
    path: list[str] = []
    if isinstance(item, dict):
        for key in ("item_category", "item_category2", "item_category3"):
            value = _clean(item.get(key))
            if value and value not in path:
                path.append(value)
    if not path:
        data = _json_attr(tile, "data-product-data")
        if isinstance(data, list) and data and isinstance(data[0], dict):
            leaf = _clean(data[0].get("productCategory"))
            if leaf:
                path.append(leaf)
    return path


def parse_tile(
    tile: Node,
    campaign: Campaign,
    valid_from: date | None = None,
    valid_to: date | None = None,
) -> PromoItem | None:
    """A discounted product tile, or None when it shows no regular price."""
    sku = tile.attributes.get("data-product")
    if not sku:
        return None
    module = tile.css_first(".price-module")
    module_cls = module.attributes.get("class", "") if module else ""
    price = _price_of(tile.css_first(".price-module__current-price"))
    if price is None:
        return None

    family = "price-module--family" in module_cls or any(
        "IKEA Family" in _clean(m.text()) for m in tile.css(".commercial-message__title")
    )
    old_price: float | None = None
    loyalty: str | None = None
    comparison = tile.css_first(".price-module__comparison-price")
    addon = tile.css_first(".price-module__addon")
    if comparison is not None:
        old_price = _price_of(comparison)
    if old_price is None and family and addon is not None:
        old_price = _price_of(addon)
        loyalty = LOYALTY
    if old_price is None:
        data = _json_attr(tile, "data-product-data")
        if isinstance(data, list) and data and isinstance(data[0], dict):
            original = data[0].get("productOriginalPriceAmount")
            if isinstance(original, int | float):
                old_price = float(original)
    if old_price is None or old_price <= price:
        return None
    if family and loyalty is None and addon is not None:
        loyalty = LOYALTY  # a Family tile that also states a strike-through price

    name_node = tile.css_first(".price-module__name-decorator")
    name = _clean(name_node.text()) if name_node else ""  # the series, e.g. "FAGERBACKEN"
    desc_node = tile.css_first(".price-module__description")
    desc = _clean(desc_node.text()) if desc_node else ""
    title = " ".join(part for part in (name, desc) if part)
    if not title:
        return None

    link = tile.css_first("a.at-product-tile__url")
    url = P.absolute_url(BASE, link.attributes.get("href")) if link else None
    if url:
        url = url.replace("www.ikea.bg:443", "www.ikea.bg")
    img = tile.css_first("img")
    image = (img.attributes.get("data-src") or img.attributes.get("src")) if img else None

    path = _category_path(tile)
    return PromoItem(
        chain=CHAIN,
        external_id=f"{campaign.slug}:{sku}",
        title=title,
        url=url,
        image_url=image or None,
        price=price,
        old_price=old_price,
        currency="EUR",
        brand="IKEA",
        description=desc or None,
        raw_category=path[0] if path else None,
        loyalty=loyalty,
        valid_from=valid_from,
        valid_to=valid_to,
        raw={
            "sku": sku,
            "series": name or None,
            "campaign": campaign.slug,
            "campaign_title": campaign.title,
            "category_path": path,
        },
    )


def parse_listing(
    html: str,
    campaign: Campaign,
    valid_from: date | None = None,
    valid_to: date | None = None,
) -> ListingPage:
    """One page of a campaign list: the full page or an infinite-scroll fragment.

    Validity found on the page overrides the dates passed in (which callers take
    from page 1, since fragments do not repeat the campaign terms)."""
    tree = HTMLParser(html)
    page = ListingPage()

    terms = " ".join(_clean(n.text()) for n in tree.css(".custom-html"))
    found_from, found_to = parse_validity(terms)
    page.valid_from = found_from or valid_from
    page.valid_to = found_to or valid_to

    scroll = tree.css_first("[data-plugin-infinitescrollwithbutton]")
    config = _json_attr(scroll, "data-plugin-infinitescrollwithbutton")
    if isinstance(config, dict) and config.get("Url"):
        page.ajax_url = urljoin(BASE, str(config["Url"]))

    body = tree.body or tree.root
    total = _TOTAL.search(_clean(body.text()) if body else "")
    page.total = int(total.group(2)) if total else None

    tiles = tree.css("div.at-product-tile[data-product]")
    page.tiles = len(tiles)
    for tile in tiles:
        item = parse_tile(tile, campaign, page.valid_from, page.valid_to)
        if item is not None:
            page.items.append(item)
    return page


def page_url(ajax_url: str, page: int) -> str:
    sep = "&" if "?" in ajax_url else "?"
    return f"{ajax_url}{sep}endlessajax=true&pg={page}"


def _card_of(link: Node) -> Node:
    node: Node | None = link
    while node is not None and node.tag not in ("main", "body"):
        if "at-card" in (node.attributes.get("class") or "").split():
            return node
        node = node.parent
    return link


def parse_brochures(html: str) -> list[BrochureItem]:
    """PDF brochures linked from /ikea-catalogue/ cards."""
    tree = HTMLParser(html)
    root = tree.css_first("main") or tree.body or tree.root
    out: list[BrochureItem] = []
    seen: set[str] = set()
    for link in root.css("a[href]"):
        href = link.attributes.get("href") or ""
        if not urlparse(href).path.lower().endswith(".pdf"):
            continue
        pdf = P.absolute_url(BASE, href)
        if not pdf:
            continue
        ext_id = _slug_of(pdf).removesuffix(".pdf").removesuffix(".PDF")
        if ext_id in seen:
            continue
        seen.add(ext_id)
        card = _card_of(link)
        title_node = card.css_first(".content-card__title") or card.css_first("h2")
        title = _clean(title_node.text()) if title_node else ""
        if not title:
            img = card.css_first("img[alt]")
            title = _clean(img.attributes.get("alt")) if img else ""
        title = title or ext_id.replace("_", " ")
        img = card.css_first("img")
        out.append(
            BrochureItem(
                chain=CHAIN,
                external_id=ext_id,
                title=title,
                url=pdf,
                pdf_url=pdf,
                cover_url=(img.attributes.get("src") or None) if img else None,
            )
        )
    return out


# --------------------------------------------------------------------------
# Adapter
# --------------------------------------------------------------------------
class IkeaPromoAdapter(ChainAdapter):
    spec = SourceSpec(
        slug="promo_ikea",
        name="IKEA offers",
        kind=SourceKind.CHAIN,
        base_url=BASE,
        schedule_minutes=360,
        rate_limit_rps=0.4,
        cache_ttl_seconds=3600,
        notes=(
            "ikea.bg (Atcom franchise site): /offers/ campaign pages and "
            "/last-chance-products, first 5 pages (60 products) of each, "
            "discounted tiles only; PDF brochures from /ikea-catalogue/."
        ),
    )
    chains = (CHAIN,)

    async def promotions(self) -> AsyncIterator[PromoItem]:
        budget = MAX_REQUESTS
        index = await self.fetch(OFFERS_URL)
        budget -= 1
        campaigns: list[Campaign] = []
        if index.ok:
            campaigns = parse_campaigns(index.text)
            if not campaigns:
                logger.warning("ikea.bg /offers/ loaded but no campaign cards parsed")
                self.degraded = True
        else:
            logger.warning("ikea.bg /offers/ fetch failed: {} {}", index.status, index.error)
        campaigns.append(LAST_CHANCE)

        seen: set[str] = set()
        for campaign in campaigns:
            if budget <= 0:
                break
            res = await self.fetch(campaign.url)
            budget -= 1
            if not res.ok:
                logger.warning("ikea.bg campaign {} fetch failed: {}", campaign.slug, res.status)
                continue
            page = parse_listing(res.text, campaign)
            if page.total and page.tiles == 0:
                logger.warning("ikea.bg {}: {} products stated, no tiles parsed", campaign.slug, page.total)
                self.degraded = True
            # Page 1 states the campaign's terms, size and paging endpoint.
            valid_from, valid_to = page.valid_from, page.valid_to
            total, ajax_url = page.total, page.ajax_url
            number = 1
            while True:
                for item in page.items:
                    sku = item.raw["sku"]
                    if sku not in seen:
                        seen.add(sku)
                        yield item
                if (
                    not page.items  # sorted "on promotion" first: no deals left
                    or page.tiles < PAGE_SIZE
                    or (total is not None and number * PAGE_SIZE >= total)
                    or not ajax_url
                    or number >= MAX_PAGES_PER_CAMPAIGN
                    or budget <= 0
                ):
                    break
                number += 1
                res = await self.fetch(page_url(ajax_url, number))
                budget -= 1
                if not res.ok:
                    break
                page = parse_listing(res.text, campaign, valid_from, valid_to)

    async def brochures(self) -> AsyncIterator[BrochureItem]:
        res = await self.fetch(CATALOGUE_URL)
        if not res.ok:
            logger.warning("ikea.bg catalogue fetch failed: {} {}", res.status, res.error)
            return
        items = parse_brochures(res.text)
        if not items:
            self.degraded = True
        for item in items:
            yield item
