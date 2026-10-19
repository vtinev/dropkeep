"""BILLA Bulgaria (billa.bg): weekly offers and brochures.

Verified against the live sites, 2026-10:

* billa.bg itself only embeds the brochure as a Publitas flipbook; there is no
  product list in its HTML. BILLA does, however, publish the same brochure as
  plain text on its accessibility site for blind and partially sighted
  shoppers, **ssbbilla.site** ("Брошура за незрящи", linked from billa.bg).
  It is server-rendered, one ``div.product`` row per brochure line:

      .actualProduct            "Кинг оферти - Hochland крема сирене 2 х 200 г"
      div #3  span.price/.currency   regular price "5.57 €" (+ "31%" mislabelled "лв.")
      div #6  span.price/.currency   promo price "3.79 €"

  Rows without a promo price are section headers ("Когато ..."), validity
  notes ("Валидност: от четвъртък 15.10. до сряда 21.10.2026 г.") or
  multi-buy offers whose prices are only in the text ("Цена за 2 бр. без
  отстъпка 3,98 € Цена за 2 бр. с отстъпка 1,99 €"). Prices are in EUR.
  The catalogue tabs (``/catalog/sedmichna-broshura``, ``predstoyashta-broshura``,
  seasonal ones) are listed as buttons on the root page; empty ones render no rows.
* Brochures: ``/promocii/sedmichna-broshura`` carries
  ``<div data-publication="https://view.publitas.com/billa-bulgaria/<slug>/">``.
  Publitas serves ``<publication>/data.json`` with the id, page count, PDF
  download URL and cover screenshot, so no viewer scraping is needed.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import AsyncIterator
from datetime import date
from typing import Any
from urllib.parse import urljoin, urlparse

from selectolax.parser import HTMLParser, Node

from pricewatch.adapters._promo import ChainAdapter
from pricewatch.adapters.base import SourceSpec
from pricewatch.core.enums import SourceKind
from pricewatch.promos.schemas import BrochureItem, PromoItem
from pricewatch.scraping import parse as P

BASE = "https://www.billa.bg"
SSB_BASE = "https://ssbbilla.site"
BROCHURE_PAGE = f"{BASE}/promocii/sedmichna-broshura"
MAX_CATALOGS = 4

# "15.10. до сряда 21.10.2026", "15,10, до сряда 21,10,2026", "19.10. до 21.10.2026",
# "15.10.-21.10.2026", "16.10. до неделя 18.10." (no year).
_RANGE_RE = re.compile(
    r"(\d{1,2})[.,](\d{1,2})[.,]?\s*(?:(\d{4})\s*)?(?:г\.?)?\s*(?:-|–|до)\s*"
    r"(?:[А-Яа-я]+\s+)?(\d{1,2})[.,](\d{1,2})(?:[.,]\s?(\d{4}))?"
)
# Offer labels that prefix a line, "<label> - <product>". Value = loyalty programme.
_LABELS: dict[str, str | None] = {
    "Кинг оферти": None,
    "Сега в Billa": None,
    "Супер цена": None,
    "Кешбек оферта": None,
    "Ново в Billa": None,
    "Само с Billa Card": "BILLA Card",
    "Само с Billa App": "BILLA App",
    "Само в Billa App": "BILLA App",
}
_LABEL_RE = re.compile(
    r"^(" + "|".join(re.escape(k) for k in _LABELS) + r")\s*[-–]\s*", re.IGNORECASE
)
# Where the product name ends and fine print begins.
_NOTE_RE = re.compile(
    r"\s(?=Произход\b|Оферта, маркирана|Продукт, маркиран|Цена за \d|Кешбек в Billa"
    r"|Валидност на офертата|До \d+ бр\. на клиент|1 изпиране =|\*)"
)
_MULTIBUY_RE = re.compile(
    r"Цена за (\d+) бр\. без отстъпка ([\d,.]+) €\s*Цена за \1 бр\. с отстъпка ([\d,.]+) €"
)
_UNIT_RE = re.compile(
    r"(?:\d+\s*[xх]\s*)?\d+(?:[.,]\d+)?\s*(?:кг|г|л|мл|бр\.)(?![А-Яа-я])", re.IGNORECASE
)


def parse_range(text: str | None, ref_year: int | None = None) -> tuple[date | None, date | None]:
    """First Bulgarian date range in `text`; a missing year comes from the end or `ref_year`."""
    m = _RANGE_RE.search(text or "")
    if not m:
        return None, None
    d1, m1, y1, d2, m2, y2 = m.groups()
    year2 = int(y2) if y2 else int(y1) if y1 else ref_year or date.today().year
    try:
        end = date(year2, int(m2), int(d2))
        start = date(int(y1) if y1 else year2, int(m1), int(d1))
    except ValueError:
        return None, None
    if start > end and not y1:  # "28.12. - 03.01.2027"
        start = start.replace(year=start.year - 1)
    return start, end


def _clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _price_pairs(cell: Node | None) -> list[tuple[str, str]]:
    """(amount, currency) pairs in a price cell, in document order."""
    if cell is None:
        return []
    prices = [_clean(n.text()) for n in cell.css("span.price")]
    currencies = [_clean(n.text()) for n in cell.css("span.currency")]
    return list(zip(prices, currencies, strict=False))


def _eur(pairs: list[tuple[str, str]]) -> float | None:
    for amount, currency in pairs:
        if currency == "€" and "%" not in amount:
            value, _ = P.parse_price(amount)
            if value:
                return value
    return None


def parse_catalog_links(html: str) -> list[str]:
    """Catalogue tabs on ssbbilla.site (weekly, upcoming, seasonal)."""
    out: list[str] = []
    for a in HTMLParser(html).css("div.buttons a[href]"):
        href = urljoin(SSB_BASE + "/", a.attributes.get("href") or "")
        if "/catalog/" in href and href not in out:
            out.append(href)
    return out


def parse_ssb_catalog(html: str, catalog: str = "sedmichna-broshura") -> list[PromoItem]:
    tree = HTMLParser(html)
    rows = tree.css("div.productSection div.product")
    default: tuple[date | None, date | None] = (None, None)
    current = default
    out: list[PromoItem] = []
    seen: set[str] = set()
    for row in rows:
        cells = [c for c in row.iter() if c.tag == "div"]
        if not cells:
            continue
        text = _clean(cells[0].text())
        if not text:
            continue
        price = _eur(_price_pairs(cells[-1])) if len(cells) >= 6 else None
        old_price = _eur(_price_pairs(cells[2])) if len(cells) >= 6 else None
        unit: str | None = None
        multibuy = _MULTIBUY_RE.search(text)
        if price is None and multibuy:
            qty, without, with_ = multibuy.groups()
            price, _ = P.parse_price(with_)
            old_price, _ = P.parse_price(without)
            unit = f"{qty} бр."
        if price is None:
            # A header or note: track the validity it announces for the rows below.
            ref_year = default[1].year if default[1] else None
            if text.startswith("Валидност") and default == (None, None):
                default = current = parse_range(text)
            elif re.match(r"(Когато|[Оо]т\s)", text):
                start, end = parse_range(text, ref_year)
                current = (start, end) if end else default
            continue

        name = text
        labels: list[str] = []
        loyalty: str | None = None
        while m := _LABEL_RE.match(name):
            label = next(k for k in _LABELS if k.lower() == m.group(1).lower())
            labels.append(label)
            loyalty = loyalty or _LABELS[label]
            name = name[m.end() :]
        parts = _NOTE_RE.split(name, maxsplit=1)
        title = parts[0].strip(" -–,")
        notes = parts[1].strip() if len(parts) > 1 else ""
        if multibuy:
            title = re.sub(r"^Мултипак оферта\s*(?:за \d+ бр\.\s*)?", "", title).strip()
        if not title:
            continue
        own_start, own_end = parse_range(notes, default[1].year if default[1] else None)
        valid_from, valid_to = (own_start, own_end) if own_end else current
        if unit is None:
            units = _UNIT_RE.findall(title)
            unit = _clean(units[-1]) if units else None
        description = " · ".join(x for x in (", ".join(labels), notes) if x) or None
        digest = hashlib.sha1(f"{title}|{price}".encode()).hexdigest()[:12]
        external_id = f"{valid_from.isoformat() if valid_from else catalog}-{digest}"
        if external_id in seen:
            continue
        seen.add(external_id)
        out.append(
            PromoItem(
                chain="billa",
                external_id=external_id,
                title=title,
                url=BROCHURE_PAGE,
                price=price,
                old_price=old_price if old_price and old_price > price else None,
                currency="EUR",
                unit=unit,
                description=description,
                loyalty=loyalty,
                valid_from=valid_from,
                valid_to=valid_to,
                raw={"catalog": catalog, "labels": labels, "line": text},
            )
        )
    return out


def parse_publitas_embeds(html: str) -> list[tuple[str, str | None]]:
    """(publication URL, embed title) for each Publitas embed on a page."""
    out: list[tuple[str, str | None]] = []
    for node in HTMLParser(html).css("[data-publication]"):
        url = (node.attributes.get("data-publication") or "").strip()
        if url.startswith("http") and url not in [u for u, _ in out]:
            out.append((url, node.attributes.get("data-publication-title")))
    return out


def publitas_data_url(publication_url: str) -> str:
    """``.../<group>/<slug>/[page/1]`` -> ``.../<group>/<slug>/data.json``."""
    path = re.sub(r"/page/\d+/?$", "", publication_url.rstrip("/"))
    return f"{path}/data.json"


def parse_publitas_data(
    text: str | dict[str, Any], chain: str, title: str | None = None
) -> BrochureItem | None:
    """A Publitas ``data.json`` document as a brochure (also used for METRO's catalogues)."""
    try:
        data = json.loads(text) if isinstance(text, str) else text
    except ValueError:
        return None
    if not isinstance(data, dict) or not data.get("id"):
        return None
    config = data.get("config") or {}
    canonical = config.get("canonicalUrl")
    if not canonical:
        return None
    origin = "{0.scheme}://{0.netloc}".format(urlparse(canonical))
    original = config.get("publicationOriginalTitle") or config.get("publicationTitle") or ""
    start, end = parse_range(original.replace("_", " "))
    name = title or original or "Брошура"
    if start and end and not _RANGE_RE.search(name):
        name = f"{name} {start:%d.%m} – {end:%d.%m.%Y}"
    cover = (data.get("coverScreenshot") or {}).get("at600")
    return BrochureItem(
        chain=chain,
        external_id=str(data["id"]),
        title=name,
        url=canonical,
        pdf_url=config.get("downloadPdfUrl") or None,
        cover_url=urljoin(origin, cover) if cover else None,
        page_count=P.to_int(data.get("numPages")),
        valid_from=start,
        valid_to=end,
    )


class BillaPromoAdapter(ChainAdapter):
    spec = SourceSpec(
        slug="promo_billa",
        name="BILLA offers",
        kind=SourceKind.CHAIN,
        base_url=BASE,
        schedule_minutes=360,
        rate_limit_rps=0.4,
        cache_ttl_seconds=3600,
        notes=(
            "Offers from BILLA's text brochure for blind shoppers (ssbbilla.site); "
            "brochures via the Publitas embed on billa.bg. About 5 requests per run."
        ),
    )
    chains = ("billa",)

    async def promotions(self) -> AsyncIterator[PromoItem]:
        root = await self.fetch(SSB_BASE + "/")
        if not root.ok:
            return
        weekly = f"{SSB_BASE}/catalog/sedmichna-broshura"
        links = parse_catalog_links(root.text) or [weekly]
        seen: set[str] = set()
        for link in links[:MAX_CATALOGS]:
            slug = link.rstrip("/").rsplit("/", 1)[-1]
            # The root page is the weekly catalogue; don't fetch it twice.
            res = root if slug == "sedmichna-broshura" and "productSection" in root.text else None
            res = res or await self.fetch(link)
            if not res.ok:
                continue
            items = parse_ssb_catalog(res.text, slug)
            if slug == "sedmichna-broshura" and not items:
                self.degraded = True
            for item in items:
                if item.external_id not in seen:
                    seen.add(item.external_id)
                    yield item

    async def brochures(self) -> AsyncIterator[BrochureItem]:
        page = await self.fetch(BROCHURE_PAGE)
        if not page.ok:
            return
        embeds = parse_publitas_embeds(page.text)
        if not embeds:
            self.degraded = True
            return
        for url, title in embeds[:4]:
            res = await self.fetch(publitas_data_url(url))
            item = parse_publitas_data(res.text, "billa", title) if res.ok else None
            if item:
                yield item
