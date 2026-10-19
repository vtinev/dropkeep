"""Kaufland Bulgaria weekly offers and brochures (verified against kaufland.bg, 2026-10).

Offers
    ``/aktualni-predlozheniya/oferti.html`` ("Всички оферти") is one
    server-rendered page holding the entire week: ~1,100 offers in ~20
    categories. The tiles are rendered from a JSON island,
    ``window.SSR['<uuid>'] = {"component": "OfferTemplate", "props": {...}}``,
    which is parsed here rather than the markup. ``props.offerData.cycles[]
    .categories[].offers[]`` carries the offer id (date + article number),
    title/subtitle, ``price`` (EUR), ``formattedOldPrice``, ``unit``, the
    validity dates and the Kaufland Card price (``loyaltyFormattedPrice``).

    Categories flagged ``main`` are the product groups ("Млечни продукти",
    "Домашни потреби"...); the rest are themes ("Супер уикенд  21.10.2026 -
    24.10.2026") that repeat offers from the main groups. The main group is used
    as ``raw_category``, and a theme's own date range narrows the validity (a
    weekend deal is listed with the whole week's dates otherwise).

    ``props.weekData.nextWeekDates`` is filled once next week's offers are
    published (late in the week); ``?kloffer-week=next`` then returns them.

    Offers have no public detail pages (the tiles link to "#"), so ``url`` is the
    offers page itself.

Brochures
    ``/broshuri.html`` lists the current leaflets as ``.m-flyer-tile`` elements
    that already carry the PDF (``data-download-url``), the validity and the
    viewer link on leaflets.kaufland.com. The viewer is the Schwarz leaflet
    service shared with Lidl, so its v4 flyer API adds the page count.

A run costs 1-2 (offers) + 1 (brochure list) + ~5 (flyer API) requests.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from datetime import date
from typing import Any
from urllib.parse import urljoin

from loguru import logger
from selectolax.parser import HTMLParser

from pricewatch.adapters._promo import ChainAdapter
from pricewatch.adapters.base import SourceSpec
from pricewatch.adapters.promo_lidl import (
    ddmm_range,
    flyer_identifier,
    parse_schwarz_flyer,
    schwarz_flyer_url,
)
from pricewatch.core.enums import SourceKind
from pricewatch.promos.schemas import BrochureItem, PromoItem
from pricewatch.scraping import parse as P

BASE = "https://www.kaufland.bg"
OFFERS_URL = f"{BASE}/aktualni-predlozheniya/oferti.html"
NEXT_WEEK_URL = f"{OFFERS_URL}?kloffer-week=next"
BROCHURES_URL = f"{BASE}/broshuri.html"
CHAIN = "kaufland"
LOYALTY = "Kaufland Card"

_SSR_RE = re.compile(r"window\.SSR\[['\"][^'\"]+['\"]\]\s*=\s*")
_THEME_DATES_RE = re.compile(r"\s*\d{2}\.\d{2}\.\d{4}\s*[-–]\s*\d{2}\.\d{2}\.\d{4}\s*$")
_PDF_UUID_RE = re.compile(r"/pdfs/([0-9a-f-]{36})/")


# --------------------------------------------------------------------------
# Offers
# --------------------------------------------------------------------------
def extract_offer_template(html: str) -> dict[str, Any] | None:
    """The ``props`` of the OfferTemplate SSR island, or None."""
    decoder = json.JSONDecoder()
    for m in _SSR_RE.finditer(html):
        try:
            obj, _ = decoder.raw_decode(html, m.end())
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("component") == "OfferTemplate":
            props = obj.get("props")
            return props if isinstance(props, dict) else None
    return None


def has_next_week(props: dict[str, Any] | None) -> bool:
    return bool(((props or {}).get("weekData") or {}).get("nextWeekDates"))


def _lines(text: Any) -> list[str]:
    if not isinstance(text, str):
        return []
    return [line.strip() for line in text.splitlines() if line.strip()]


def _money(raw: Any) -> float | None:
    if isinstance(raw, int | float):
        return float(raw) if raw > 0 else None
    if isinstance(raw, str) and raw.strip():
        amount, _ = P.parse_price(raw, "EUR")
        return amount if amount and amount > 0 else None
    return None


def _day(raw: Any) -> date | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _offer_title(offer: dict[str, Any]) -> str | None:
    words: list[str] = []
    for part in (*_lines(offer.get("title")), *_lines(offer.get("subtitle"))):
        if part.casefold() not in (w.casefold() for w in words):
            words.append(part)
    if words:
        return P.clean_text(" ".join(words))
    # Group discounts have no title: "-40% отстъпка с KAUFLAND CARD XTRA" +
    # "на всички слънцезащитни продукти bevola".
    return P.clean_text(" ".join(_lines(offer.get("detailTitle")) + _lines(offer.get("detailDescription"))))


def _offer_brand(offer: dict[str, Any]) -> str | None:
    """Kaufland puts the brand in ``title`` when the description repeats it
    first (``title`` "K-Classic", ``detailDescription`` "K-CLASSIC\\nсурово")."""
    title = P.clean_text(offer.get("title"))
    desc = _lines(offer.get("detailDescription"))
    detail = P.clean_text(offer.get("detailTitle"))
    if title and desc and detail and desc[0].casefold() == title.casefold() != detail.casefold():
        return title
    return None


def parse_offer(
    offer: dict[str, Any],
    category: str | None,
    theme_window: tuple[date | None, date | None] = (None, None),
    page_url: str = OFFERS_URL,
) -> PromoItem | None:
    offer_id = offer.get("offerId")
    title = _offer_title(offer)
    if not offer_id or not title:
        return None

    price = _money(offer.get("price"))
    old_price = _money(offer.get("formattedOldPrice"))
    card_price = _money(offer.get("loyaltyFormattedPrice"))
    loyalty = None
    notes: list[str] = []
    if price is None and card_price is not None:
        # Card-only deal: the card price is the offer.
        price, old_price, loyalty = card_price, _money(offer.get("loyaltyFormattedOldPrice")), LOYALTY
    elif card_price is not None and price is not None and card_price < price:
        notes.append(f"С {LOYALTY}: {card_price:.2f} €".replace(".", ","))
    if old_price is not None and price is not None and old_price <= price:
        old_price = None

    discount_pct = None
    discount = offer.get("discount")
    if old_price is None and isinstance(discount, int | float) and discount > 0:
        discount_pct = float(discount)

    valid_from = _day(offer.get("dateFrom"))
    valid_to = _day(offer.get("dateTo"))
    theme_from, theme_to = theme_window
    if theme_from and (valid_from is None or theme_from > valid_from):
        valid_from = theme_from
    if theme_to and (valid_to is None or theme_to < valid_to):
        valid_to = theme_to

    if _lines(offer.get("title")) or _lines(offer.get("subtitle")):
        # Otherwise the description already went into the title.
        notes.append(" ".join(_lines(offer.get("detailDescription"))))
    image = offer.get("listImage") or next(iter(offer.get("detailImages") or []), None)

    return PromoItem(
        chain=CHAIN,
        external_id=str(offer_id),
        title=title,
        url=page_url,
        image_url=image,
        price=price,
        old_price=old_price,
        currency="EUR",
        discount_pct=discount_pct,
        unit=P.clean_text(offer.get("unit")),
        brand=_offer_brand(offer),
        description=P.clean_text(" · ".join(n for n in notes if n)) or None,
        raw_category=category,
        loyalty=loyalty,
        valid_from=valid_from,
        valid_to=valid_to,
        raw={
            "kl_nr": offer.get("klNr"),
            "label": offer.get("label"),
            "card_price": card_price,
            "card_discount": offer.get("loyaltyDiscount") or None,
            "detail_title": offer.get("detailTitle"),
        },
    )


def parse_offers(html: str, page_url: str = OFFERS_URL) -> list[PromoItem]:
    """Every offer on an offers page, once, labelled with its main category."""
    props = extract_offer_template(html)
    if not props:
        return []
    categories = [
        cat
        for cycle in (props.get("offerData") or {}).get("cycles") or []
        for cat in (cycle or {}).get("categories") or []
        if isinstance(cat, dict)
    ]
    main_of: dict[str, str] = {}
    window_of: dict[str, tuple[date | None, date | None]] = {}
    for cat in categories:
        label = P.clean_text(cat.get("displayName")) or ""
        for offer in cat.get("offers") or []:
            oid = offer.get("offerId")
            if not oid:
                continue
            if cat.get("main"):
                main_of.setdefault(oid, label)
            elif _THEME_DATES_RE.search(label):
                window_of.setdefault(oid, ddmm_range(label))

    items: list[PromoItem] = []
    seen: set[str] = set()
    for cat in categories:
        theme = _THEME_DATES_RE.sub("", P.clean_text(cat.get("displayName")) or "") or None
        for offer in cat.get("offers") or []:
            oid = offer.get("offerId")
            if not oid or oid in seen:
                continue
            seen.add(oid)
            try:
                item = parse_offer(
                    offer, main_of.get(oid) or theme, window_of.get(oid, (None, None)), page_url
                )
            except Exception as exc:  # one odd offer must not sink the page
                logger.debug("Kaufland offer {} skipped: {}", oid, exc)
                continue
            if item:
                items.append(item)
    return items


# --------------------------------------------------------------------------
# Brochures
# --------------------------------------------------------------------------
_BROCHURE_TITLES = {
    "aktualna-broshura": "Актуална брошура",
    "nonfood": "Нехранителни стоки",
    "grija-za-biudjeta": "Грижа за бюджета",
}


def _brochure_title(tile_title: str | None, parameter: str | None, subcategory: str | None) -> str:
    if tile_title:
        return tile_title.removeprefix("Kaufland:").strip() or tile_title
    if parameter in _BROCHURE_TITLES:
        return _BROCHURE_TITLES[parameter]
    # Unknown slugs (e.g. "white-edge", "imbiss") are shown as-is; neither the
    # tile nor the leaflet API carries a nicer name.
    slug = (parameter or subcategory or "").replace("-", " ").strip()
    return f"Брошура: {slug}" if slug else "Брошура"


def parse_brochures(html: str) -> list[BrochureItem]:
    out: list[BrochureItem] = []
    for tile in HTMLParser(html).css(".m-flyer-tile"):
        link = tile.css_first("a[href]")
        href = urljoin(BASE, link.attributes.get("href") or "") if link else ""
        pdf = tile.attributes.get("data-download-url") or None
        if not href and not pdf:
            continue
        img = tile.css_first("img")
        cover = None
        if img:
            srcset = img.attributes.get("data-srcset") or ""
            sizes = [s.strip().split(" ")[0] for s in srcset.split(",") if s.strip()]
            # The 666px rendition is legible; the 150px default is a thumbnail.
            cover = next((s for s in sizes if "rs:fit:666" in s), None) or img.attributes.get("data-src")
        valid_from, valid_to = ddmm_range(P.select_text(tile, ".m-flyer-tile__validity-date"))
        uuid = _PDF_UUID_RE.search(pdf or "")
        ident = flyer_identifier(href) if href else None
        external_id = uuid.group(1) if uuid else (ident[0] if ident else href)
        out.append(
            BrochureItem(
                chain=CHAIN,
                external_id=external_id,
                title=_brochure_title(
                    P.clean_text(img.attributes.get("title")) if img else None,
                    tile.attributes.get("data-parameter"),
                    tile.attributes.get("data-subcategory"),
                ),
                url=href or pdf or BROCHURES_URL,
                pdf_url=pdf,
                cover_url=cover,
                valid_from=valid_from,
                valid_to=valid_to,
            )
        )
    return out


# --------------------------------------------------------------------------
# Adapter
# --------------------------------------------------------------------------
class KauflandPromoAdapter(ChainAdapter):
    spec = SourceSpec(
        slug="promo_kaufland",
        name="Kaufland offers",
        kind=SourceKind.CHAIN,
        base_url=BASE,
        schedule_minutes=360,
        rate_limit_rps=0.3,
        cache_ttl_seconds=3600,
        notes=(
            "kaufland.bg 'Всички оферти' page (OfferTemplate SSR JSON, whole week in one "
            "~4 MB page; next week when published) + /broshuri.html with the Schwarz "
            "leaflet API for page counts. ~8 requests per run."
        ),
    )
    chains = (CHAIN,)

    async def promotions(self) -> AsyncIterator[PromoItem]:
        res = await self.fetch(OFFERS_URL)
        if not res.ok:
            logger.warning("Kaufland offers page failed: {} {}", res.status, res.error)
            return
        items = parse_offers(res.text)
        if not items:
            self.degraded = True
            logger.warning("Kaufland offers page loaded but no offers were parsed")
            return
        seen = {i.external_id for i in items}
        for item in items:
            yield item

        if has_next_week(extract_offer_template(res.text)):
            nxt = await self.fetch(NEXT_WEEK_URL, referer=OFFERS_URL)
            if nxt.ok:
                for item in parse_offers(nxt.text, NEXT_WEEK_URL):
                    if item.external_id not in seen:
                        seen.add(item.external_id)
                        yield item

    async def brochures(self) -> AsyncIterator[BrochureItem]:
        res = await self.fetch(BROCHURES_URL)
        if not res.ok:
            logger.warning("Kaufland brochure page failed: {} {}", res.status, res.error)
            return
        items = parse_brochures(res.text)
        if not items:
            self.degraded = True
            logger.warning("Kaufland brochure page loaded but no leaflets were found")
            return
        for item in items:
            yield await self._with_page_count(item)

    async def _with_page_count(self, item: BrochureItem) -> BrochureItem:
        ident = flyer_identifier(item.url)
        if not ident:
            return item
        res = await self.fetch(schwarz_flyer_url(*ident))
        if not res.ok:
            return item
        try:
            flyer = parse_schwarz_flyer(res.json())
        except ValueError:
            return item
        if not flyer:
            return item
        return item.model_copy(
            update={
                "page_count": flyer.get("page_count"),
                "pdf_url": item.pdf_url or flyer.get("pdf_url"),
                "valid_from": item.valid_from or flyer.get("valid_from"),
                "valid_to": item.valid_to or flyer.get("valid_to"),
            }
        )
