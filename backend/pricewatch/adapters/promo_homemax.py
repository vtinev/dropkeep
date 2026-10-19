"""HomeMax (home-max.bg) brochure products, hot offers and brochures.

Verified against the live site, 2026-10. Note the domain is ``home-max.bg``
(``www.``); ``homemax.bg`` serves a self-signed certificate and 404s.

* Plain server-rendered HTML.
* ``/home-max-brochures/`` lists brochures as ``div.single-brochure`` cards:
  title, viewer link, cover, PDF link and "За периода 07.10 - 03.11.2026".
* ``/home-max-brochures/<slug>/products/`` lists every product in that
  brochure, with the brochure's category links in the sidebar
  (``.../products/<id>/<slug>/``). ``?pCount=N`` is honoured for large N, so
  one request per category returns the whole category without paging.
* ``/hot-offers/`` ("Горещи оферти") is a separate list, 16 cards per page,
  ``/hot-offers/page/N/``; ``pCount`` is ignored there and cards carry no
  category.
* Cards (``div.product-box-item``): title, link, ``data-productid``, image,
  optional ``.old-price``, ``.promo-price`` (``12.<sup>99</sup> €``),
  ``.discount-percentage`` and ``.price-info-text`` ("Цена за бройка").
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import date
from urllib.parse import urljoin

from selectolax.parser import HTMLParser, Node

from pricewatch.adapters._promo import ChainAdapter
from pricewatch.adapters.base import SourceSpec
from pricewatch.core.enums import SourceKind
from pricewatch.promos.schemas import BrochureItem, PromoItem
from pricewatch.scraping import parse as P

BASE = "https://www.home-max.bg"
BROCHURES_URL = f"{BASE}/home-max-brochures/"
HOT_URL = f"{BASE}/hot-offers/"
CATEGORY_PAGE_SIZE = 500
MAX_HOT_PAGES = 10
_PERIOD = re.compile(r"(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?\s*[-–]\s*(\d{1,2})\.(\d{1,2})\.(\d{4})")
_CATEGORY_LINK = re.compile(r"/home-max-brochures/[^/]+/products/(\d+)/[^/]+/?$")


def parse_period(text: str) -> tuple[date | None, date | None]:
    """'За периода 07.10 - 03.11.2026' -> (2026-10-07, 2026-11-03)."""
    match = _PERIOD.search(text or "")
    if not match:
        return None, None
    d1, m1, y1, d2, m2, y2 = match.groups()
    end_year = int(y2)
    start_year = int(y1) if y1 else (end_year - 1 if int(m1) > int(m2) else end_year)
    try:
        return date(start_year, int(m1), int(d1)), date(end_year, int(m2), int(d2))
    except ValueError:
        return None, None


def brochure_slug(url: str) -> str:
    match = re.search(r"/home-max-brochures/([^/]+)/?", url)
    return match.group(1) if match else url


def parse_brochures(html: str) -> list[BrochureItem]:
    tree = HTMLParser(html)
    out: list[BrochureItem] = []
    for card in tree.css("div.single-brochure"):
        link = card.css_first(".article-header a") or card.css_first("a[href*='/home-max-brochures/']")
        href = link.attributes.get("href") if link else None
        if not href:
            continue
        url = urljoin(BASE, href)
        pdf = next(
            (a.attributes.get("href") for a in card.css("a[href]") if ".pdf" in (a.attributes.get("href") or "")),
            None,
        )
        img = card.css_first("img")
        valid_from, valid_to = parse_period(P.text_of(card.css_first(".article-date")))
        out.append(
            BrochureItem(
                chain="homemax",
                external_id=brochure_slug(url),
                title=P.text_of(link) or (link.attributes.get("title") or "HomeMax брошура"),
                url=url,
                pdf_url=urljoin(BASE, pdf) if pdf else None,
                cover_url=img.attributes.get("src") if img else None,
                valid_from=valid_from,
                valid_to=valid_to,
            )
        )
    return out


def current_brochure(brochures: list[BrochureItem], today: date | None = None) -> BrochureItem | None:
    """The brochure running today, else the newest listed (the site lists newest first)."""
    today = today or date.today()
    for b in brochures:
        if b.valid_from and b.valid_to and b.valid_from <= today <= b.valid_to:
            return b
    return brochures[0] if brochures else None


def parse_categories(html: str) -> list[tuple[str, str]]:
    """Top-level sidebar categories on a brochure products page -> [(url, label)].

    The sidebar (``div.filter-box``) holds the full category tree; top-level
    entries are ``a.filter-box-title-text`` (Баня, Кухня, ... Разпродажба).
    Falls back to every category link if that class disappears."""
    tree = HTMLParser(html)
    out: dict[str, str] = {}
    links = tree.css("a.filter-box-title-text[href]") or tree.css("a[href]")
    for a in links:
        href = a.attributes.get("href") or ""
        if _CATEGORY_LINK.search(href):
            out.setdefault(urljoin(BASE, href), P.text_of(a))
    return list(out.items())


def _price(node: Node | None) -> float | None:
    if node is None:
        return None
    holder = node.css_first(".price-holder") or node
    # '12.<sup>99</sup>' -> '12.99'; thousands may be space-separated.
    raw = re.sub(r"\s+", "", holder.text(deep=True, separator=""))
    amount, _ = P.parse_price(raw, "EUR")
    return amount


def parse_cards(
    html: str,
    *,
    campaign: str,
    raw_category: str | None = None,
    valid_from: date | None = None,
    valid_to: date | None = None,
) -> list[PromoItem]:
    tree = HTMLParser(html)
    items: list[PromoItem] = []
    for card in tree.css("div.product-box-item"):
        img = card.css_first("img.product-main-image")
        link = card.css_first(".product-image-box a[href]")
        pid = (img.attributes.get("data-productid") if img else None) or (
            (card.css_first("[data-productid]") or card).attributes.get("data-productid")
        )
        title = P.text_of(card.css_first(".product-box-title")) or (
            link.attributes.get("title") if link else ""
        )
        if not pid or not title:
            continue
        price = _price(card.css_first(".promo-price"))
        old_price = _price(card.css_first(".old-price"))
        if old_price is not None and price is not None and old_price <= price:
            old_price = None
        pct_text = P.text_of(card.css_first(".discount-percentage"))
        pct = re.search(r"(\d+(?:[.,]\d+)?)", pct_text)
        unit_text = P.text_of(card.css_first(".price-info-text"))
        unit = re.sub(r"^Цена за\s*", "", unit_text).strip() or None
        currency_text = P.text_of(card.css_first(".promo-price .currency"))
        items.append(
            PromoItem(
                chain="homemax",
                external_id=f"{pid}:{campaign}",
                title=title,
                url=urljoin(BASE, link.attributes["href"]) if link else None,
                image_url=img.attributes.get("src") if img else None,
                price=price,
                old_price=old_price,
                currency="BGN" if "лв" in currency_text else "EUR",
                discount_pct=float(pct.group(1).replace(",", ".")) if pct and old_price is None else None,
                unit=unit,
                raw_category=raw_category,
                valid_from=valid_from,
                valid_to=valid_to,
                raw={"product_id": pid, "discount_label": pct_text or None},
            )
        )
    return items


def hot_page_count(html: str) -> int:
    pages = [int(n) for n in re.findall(r"/hot-offers/page/(\d+)/", html)]
    return max(pages, default=1)


class HomeMaxPromoAdapter(ChainAdapter):
    spec = SourceSpec(
        slug="promo_homemax",
        name="HomeMax offers",
        kind=SourceKind.CHAIN,
        base_url=BASE,
        schedule_minutes=360,
        rate_limit_rps=0.4,
        cache_ttl_seconds=3600,
        notes="Server HTML: current brochure's products per category (pCount=500) "
        "plus /hot-offers/ pages; brochure list with PDFs.",
    )
    chains = ("homemax",)

    async def promotions(self) -> AsyncIterator[PromoItem]:
        seen: set[str] = set()
        res = await self.fetch(BROCHURES_URL)
        brochure = current_brochure(parse_brochures(res.text)) if res.ok else None
        if brochure is not None:
            slug = brochure.external_id
            root = await self.fetch(f"{brochure.url.rstrip('/')}/products/")
            categories = parse_categories(root.text) if root.ok else []
            if root.ok and not categories:
                self.degraded = True
            for url, label in categories:
                page = await self.fetch(f"{url}?pCount={CATEGORY_PAGE_SIZE}")
                if not page.ok:
                    continue
                for item in parse_cards(
                    page.text,
                    campaign=slug,
                    raw_category=label or None,
                    valid_from=brochure.valid_from,
                    valid_to=brochure.valid_to,
                ):
                    if item.raw["product_id"] not in seen:
                        seen.add(item.raw["product_id"])
                        yield item

        pages = 1
        n = 1
        while n <= pages and n <= MAX_HOT_PAGES:
            url = HOT_URL if n == 1 else f"{HOT_URL}page/{n}/"
            page = await self.fetch(url)
            if not page.ok:
                break
            if n == 1:
                pages = hot_page_count(page.text)
            for item in parse_cards(page.text, campaign="hot-offers"):
                if item.raw["product_id"] not in seen:
                    seen.add(item.raw["product_id"])
                    yield item
            n += 1
        if not seen:
            self.degraded = True

    async def brochures(self) -> AsyncIterator[BrochureItem]:
        res = await self.fetch(BROCHURES_URL)
        if not res.ok:
            return
        items = parse_brochures(res.text)
        if not items:
            self.degraded = True
        for item in items:
            yield item
