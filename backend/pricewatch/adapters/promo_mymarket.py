"""My Market supermarkets (www.my-market.bg - note the hyphen; mymarket.bg does
not resolve): current brochures and the featured promo products.

Verified against the live site, 2026-10 (plain PHP pages):

* ``/brochures.php`` lists the current brochures as ``.blog-holder`` cards:
  link ``brochure.php?libID=<id>``, a full-size first-page JPEG and a caption
  with the range (``Брошура Май Маркет 08.10. - 21.10.2026 г.``).
* Each ``brochure.php?libID=<id>`` page boots an r3d flipbook with
  ``pdfUrl:'pdfs/<file>.pdf'`` - one extra request per brochure for the PDF.
* ``/specials.php`` shows ~a dozen featured products (``.single-product``)
  with name / brand / quantity, but the prices and dates exist only inside the
  product images, so those promotions are yielded without price or validity.
  An image-only tile with no name (the "period" banner) is skipped.
* robots.txt is absent (404).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import AsyncIterator
from urllib.parse import quote, urljoin

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from pricewatch.adapters._dates import date_range
from pricewatch.adapters._promo import ChainAdapter
from pricewatch.adapters.base import SourceSpec
from pricewatch.core.enums import SourceKind
from pricewatch.promos.schemas import BrochureItem, PromoItem
from pricewatch.scraping import parse as P

BASE = "https://www.my-market.bg/"
BROCHURES_URL = urljoin(BASE, "brochures.php")
SPECIALS_URL = urljoin(BASE, "specials.php")

_LIB_ID_RE = re.compile(r"libID=(\d+)")
_PDF_RE = re.compile(r"pdfUrl\s*:\s*['\"]([^'\"]+\.pdf)['\"]")
_IMAGE_ID_RE = re.compile(r"images/(\d+)_")
_UNIT_PREFIX_RE = re.compile(r"^за\s+", re.IGNORECASE)


def _abs(href: str | None) -> str | None:
    """Absolute URL; the site uses raw spaces in image file names."""
    if not href:
        return None
    return quote(urljoin(BASE, href.strip()), safe=":/?#=&%")


def parse_brochures(html: str) -> list[BrochureItem]:
    tree = HTMLParser(html)
    out: list[BrochureItem] = []
    seen: set[str] = set()
    for card in tree.css(".blog-holder"):
        link = card.css_first('a[href*="libID="]')
        href = link.attributes.get("href") if link else None
        match = _LIB_ID_RE.search(href or "")
        if not match or match.group(1) in seen:
            continue
        seen.add(match.group(1))
        caption = P.clean_text(P.select_text(card, ".date-posted")) or "Брошура My Market"
        start, end = date_range(caption)
        title = re.sub(r"\s*\d{1,2}\.\d{1,2}\..*$", "", caption).strip() or caption
        img = card.css_first("img")
        out.append(
            BrochureItem(
                chain="mymarket",
                external_id=match.group(1),
                title=title,
                url=_abs(href) or BROCHURES_URL,
                cover_url=_abs(img.attributes.get("src")) if img else None,
                valid_from=start,
                valid_to=end,
            )
        )
    return out


def parse_pdf_url(html: str) -> str | None:
    match = _PDF_RE.search(html or "")
    return _abs(match.group(1)) if match else None


def parse_specials(html: str) -> list[PromoItem]:
    tree = HTMLParser(html)
    out: list[PromoItem] = []
    seen: set[str] = set()
    for product in tree.css(".single-product"):
        name = P.clean_text(P.select_text(product, ".product-title"))
        if not name:
            continue
        detail = P.clean_text(P.select_text(product, ".brand"))
        quantity = P.clean_text(P.select_text(product, ".quantity"))
        img = product.css_first("img")
        src = img.attributes.get("src") if img else None
        match = _IMAGE_ID_RE.search(src or "")
        external_id = (
            match.group(1)
            if match
            else hashlib.sha1(f"{name}|{detail}".encode(), usedforsecurity=False).hexdigest()[:16]
        )
        if external_id in seen:
            continue
        seen.add(external_id)
        out.append(
            PromoItem(
                chain="mymarket",
                external_id=external_id,
                title=" ".join(part for part in (name, detail) if part),
                url=SPECIALS_URL,
                image_url=_abs(src),
                unit=_UNIT_PREFIX_RE.sub("", quantity) if quantity else None,
                raw={"name": name, "detail": detail},
            )
        )
    return out


class MyMarketAdapter(ChainAdapter):
    spec = SourceSpec(
        country="BG",
        slug="promo_mymarket",
        name="My Market promotions",
        kind=SourceKind.CHAIN,
        base_url="https://www.my-market.bg",
        rate_limit_rps=0.3,
        schedule_minutes=360,
        cache_ttl_seconds=3600,
        notes="Brochures (with PDF) and featured products from www.my-market.bg. Product prices "
        "are only printed inside images, so promotions carry no price. ~4 requests per run.",
    )
    chains = ("mymarket",)

    async def promotions(self) -> AsyncIterator[PromoItem]:
        res = await self.fetch(SPECIALS_URL)
        if not res.ok:
            raise RuntimeError(
                f"my-market specials: HTTP {res.status}{' blocked' if res.blocked else ''}"
            )
        items = parse_specials(res.text)
        if not items:
            self.degraded = True
        for item in items:
            yield item

    async def brochures(self) -> AsyncIterator[BrochureItem]:
        res = await self.fetch(BROCHURES_URL)
        if not res.ok:
            raise RuntimeError(
                f"my-market brochures: HTTP {res.status}{' blocked' if res.blocked else ''}"
            )
        for item in parse_brochures(res.text)[:6]:
            viewer = await self.fetch(item.url)
            if viewer.ok:
                item.pdf_url = parse_pdf_url(viewer.text)
            yield item
