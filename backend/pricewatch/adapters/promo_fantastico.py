"""Fantastico (fantastico.bg): promoted staples and brochures.

Verified against the live site, 2026-10:

* Brochures: ``/special-offers`` renders one ``div.brochure-switch`` per
  brochure, ``data-url`` = the FlippingBook viewer
  (``online.flippingbook.com/view/<id>/``), ``.brochure-title``,
  ``.brochure-description`` = "15.10.2026 - 21.10.2026 г." and a cover ``img``.
  FlippingBook exposes no product data, so the brochure itself is the offer list.
* Offers: the footer links the daily price file Bulgarian chains must publish
  for the Consumer Protection Commission (КЗП), ``/files/kzp/fantastico.csv``:
  one row per store x product with "Цена на дребно" and "Цена в промоция"
  (EUR). It covers the regulated basket of staples (~570 products on promotion
  out of ~2,100), not the whole brochure, and carries no promotion dates.
  Promo prices are the same in every store, so rows are folded per product
  code. The file is ~10 MB (all 42 stores) but it is a single request.
  (``/products/fantastico/prm`` is a separate legal disclosure page that was
  a month stale when checked, so it is not used.)
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from collections.abc import AsyncIterator
from datetime import date
from urllib.parse import urljoin

from selectolax.parser import HTMLParser

from pricewatch.adapters._promo import ChainAdapter
from pricewatch.adapters.base import SourceSpec
from pricewatch.adapters.promo_billa import parse_range
from pricewatch.core.enums import SourceKind
from pricewatch.promos.schemas import BrochureItem, PromoItem
from pricewatch.scraping import parse as P

BASE = "https://www.fantastico.bg"
OFFERS_URL = f"{BASE}/special-offers"
_FLIPBOOK_ID_RE = re.compile(r"/view/(\d+)")

COL_NAME = "Наименование на продукта"
COL_CODE = "Код на продукта"
COL_CATEGORY = "Категория"
COL_PRICE = "Цена на дребно"
COL_PROMO = "Цена в промоция"


def kzp_url(day: date | None = None) -> str:
    # The site appends the date as a cache-buster; keep it so each day is fetched fresh.
    return f"{BASE}/files/kzp/fantastico.csv?d={(day or date.today()).isoformat()}"


def parse_kzp_csv(text: str) -> list[PromoItem]:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    if not reader.fieldnames or COL_PROMO not in reader.fieldnames:
        return []
    names: dict[str, str] = {}
    categories: dict[str, str] = {}
    prices: dict[str, Counter[tuple[float, float | None]]] = {}
    for row in reader:
        promo = P.to_float((row.get(COL_PROMO) or "").strip())
        code = (row.get(COL_CODE) or "").strip()
        if not promo or not code:
            continue
        regular = P.to_float((row.get(COL_PRICE) or "").strip())
        names.setdefault(code, P.clean_text(row.get(COL_NAME)) or "")
        categories.setdefault(code, (row.get(COL_CATEGORY) or "").strip())
        prices.setdefault(code, Counter())[(promo, regular)] += 1
    out: list[PromoItem] = []
    for code, counter in prices.items():
        if not names.get(code):
            continue
        (promo, regular), stores = counter.most_common(1)[0]
        out.append(
            PromoItem(
                chain="fantastico",
                external_id=f"{code}-{promo:.2f}",
                title=names[code],
                price=promo,
                old_price=regular if regular and regular > promo else None,
                currency="EUR",
                raw={
                    "code": code,
                    "kzp_category": categories.get(code),
                    "stores": sum(counter.values()),
                    "stores_at_price": stores,
                },
            )
        )
    return out


def parse_brochures(html: str) -> list[BrochureItem]:
    out: list[BrochureItem] = []
    seen: set[str] = set()
    for node in HTMLParser(html).css("div.brochure-switch[data-url]"):
        url = (node.attributes.get("data-url") or "").strip()
        m = _FLIPBOOK_ID_RE.search(url)
        if not m or m.group(1) in seen:
            continue
        seen.add(m.group(1))
        name = P.clean_text(P.select_text(node, ".brochure-title")) or "Брошура"
        if "легенда" in name.lower():
            continue  # the price-legend explainer is listed like a brochure but is not one
        dates = P.clean_text(P.select_text(node, ".brochure-description")) or ""
        start, end = parse_range(dates)
        img = node.css_first("img.brochure-image")
        cover = img.attributes.get("src") if img else None
        title = f"{name} {start:%d.%m} – {end:%d.%m.%Y}" if start and end else name
        out.append(
            BrochureItem(
                chain="fantastico",
                external_id=m.group(1),
                title=title,
                url=url,
                cover_url=urljoin(BASE + "/", cover) if cover else None,
                valid_from=start,
                valid_to=end,
            )
        )
    return out


class FantasticoPromoAdapter(ChainAdapter):
    spec = SourceSpec(
        slug="promo_fantastico",
        name="Fantastico offers",
        kind=SourceKind.CHAIN,
        base_url=BASE,
        schedule_minutes=360,
        rate_limit_rps=0.3,
        cache_ttl_seconds=3600,
        notes=(
            "Offers from the daily КЗП price file (staples only, no dates); brochures are "
            "FlippingBook viewers listed on /special-offers. 2 requests per run."
        ),
    )
    chains = ("fantastico",)

    async def promotions(self) -> AsyncIterator[PromoItem]:
        res = await self.fetch(kzp_url())
        if not res.ok:
            return
        items = parse_kzp_csv(res.text)
        if not items:
            self.degraded = True
        for item in items:
            yield item

    async def brochures(self) -> AsyncIterator[BrochureItem]:
        res = await self.fetch(OFFERS_URL)
        if not res.ok:
            return
        items = parse_brochures(res.text)
        if not items:
            self.degraded = True
        for item in items:
            yield item
