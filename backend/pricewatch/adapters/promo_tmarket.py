"""T MARKET (tmarket.bg): promoted staples and regional brochures.

Verified against the live site, 2026-10 (CloudCart storefront):

* Brochures: ``/page/active-brochures`` is filled client-side from
  ``cdncloudcart.com/17690/files/doc/brochuresdata.json`` - a list of
  ``{id, title, url (FlippingBook viewer), startDate, endDate, imageUrl,
  associatedStores[]}``. The same title is published in several regional
  editions (national, former CBA "Кроки" stores, Sofia/Plovdiv leaflet), told
  apart only by their store lists, so the store count goes into the title.
  The CDN keeps stale copies for days; the site adds a ``v=`` query to bust
  it, and so do we.
* Offers: "Цени за деня" embeds ``ftp.cloudcart.com/tmarket_kzp/viewer.php``,
  T MARKET's daily КЗП price file; ``&download=1`` returns it as CSV (~3.6 MB,
  every store). Columns include the promo price in EUR, "Валидност"
  ("13.10.2026-19.10.2026"), "Тип промоция" ("КБ" = Карта Благодаря loyalty
  price, "1+1") and the discount. ~130 promoted staples; prices are identical
  across stores, so rows are folded per product code.
"""

from __future__ import annotations

import csv
import io
import json
import time
from collections import Counter
from collections.abc import AsyncIterator
from datetime import date

from pricewatch.adapters._promo import ChainAdapter
from pricewatch.adapters.base import SourceSpec
from pricewatch.adapters.promo_billa import parse_range
from pricewatch.core.enums import SourceKind
from pricewatch.promos.schemas import BrochureItem, PromoItem
from pricewatch.scraping import parse as P

BASE = "https://tmarket.bg"
CDN = "https://cdncloudcart.com/17690/files"
KZP_URL = "https://ftp.cloudcart.com/tmarket_kzp/viewer.php?embed=1&clean=1&download=1"
LOYALTY = {"КБ": "Карта Благодаря"}

COL_NAME = "Наименование на продукта"
COL_CODE = "Код на продукта"
COL_CATEGORY = "Категория"
COL_PRICE = "Цена на дребно в €"
COL_PROMO = "Цена в промоция в €"
COL_VALID = "Валидност"
COL_TYPE = "Тип промоция"
COL_PCT = "Процентно намаление"


def brochures_url(now: float | None = None) -> str:
    # Hourly cache-buster: fresh enough for weekly brochures, still cacheable.
    return f"{CDN}/doc/brochuresdata.json?v={int((now or time.time()) // 3600)}"


def parse_kzp_csv(text: str) -> list[PromoItem]:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    if not reader.fieldnames or COL_PROMO not in reader.fieldnames:
        return []
    first: dict[str, dict[str, str]] = {}
    offers: dict[str, Counter[tuple]] = {}
    for row in reader:
        promo = P.to_float((row.get(COL_PROMO) or "").strip())
        code = (row.get(COL_CODE) or "").strip()
        if not promo or not code:
            continue
        key = (
            promo,
            P.to_float((row.get(COL_PRICE) or "").strip()),
            (row.get(COL_VALID) or "").strip(),
            (row.get(COL_TYPE) or "").strip(),
        )
        first.setdefault(code, row)
        offers.setdefault(code, Counter())[key] += 1
    out: list[PromoItem] = []
    for code, counter in offers.items():
        row = first[code]
        title = P.clean_text(row.get(COL_NAME))
        if not title:
            continue
        (promo, regular, validity, kind), _ = counter.most_common(1)[0]
        start, end = parse_range(validity)
        pct = (row.get(COL_PCT) or "").strip()
        # Loyalty types go to `loyalty`; mechanics such as "1+1" are worth showing.
        description = kind if kind and kind not in LOYALTY else None
        out.append(
            PromoItem(
                chain="tmarket",
                external_id=f"{code}-{start.isoformat() if start else f'{promo:.2f}'}",
                title=title,
                price=promo,
                old_price=regular if regular and regular > promo else None,
                currency="EUR",
                description=description,
                loyalty=LOYALTY.get(kind),
                valid_from=start,
                valid_to=end,
                raw={
                    "code": code,
                    "kzp_category": (row.get(COL_CATEGORY) or "").strip(),
                    "promo_type": kind,
                    "discount": pct,
                    "stores": sum(counter.values()),
                },
            )
        )
    return out


def _date(raw: str | None) -> date | None:
    try:
        return date.fromisoformat((raw or "")[:10])
    except ValueError:
        return None


def parse_brochures(text: str, today: date | None = None) -> list[BrochureItem]:
    try:
        data = json.loads(text)
    except ValueError:
        return []
    today = today or date.today()
    out: list[BrochureItem] = []
    for b in data if isinstance(data, list) else []:
        url, title, bid = b.get("url"), P.clean_text(b.get("title")), b.get("id")
        if not url or not title or not bid:
            continue
        start, end = _date(b.get("startDate")), _date(b.get("endDate"))
        if end and end < today:
            continue
        if title.isupper():  # "БРОШУРА КАРТА БЛАГОДАРЯ" -> "Брошура Карта Благодаря"
            title = title.capitalize().replace("карта благодаря", "Карта Благодаря")
        stores = b.get("associatedStores") or []
        if len(stores) == 1 and stores[0].get("city"):
            title = f"{title} – {stores[0]['city']}"
        elif len(stores) > 1:
            title = f"{title} ({len(stores)} магазина)"
        image = (b.get("imageUrl") or "").lstrip("/")
        out.append(
            BrochureItem(
                chain="tmarket",
                external_id=str(bid),
                title=title,
                url=url,
                cover_url=f"{CDN}/image/{image}" if image else None,
                valid_from=start,
                valid_to=end,
            )
        )
    return out


class TMarketPromoAdapter(ChainAdapter):
    spec = SourceSpec(
        slug="promo_tmarket",
        name="T MARKET offers",
        kind=SourceKind.CHAIN,
        base_url=BASE,
        schedule_minutes=360,
        rate_limit_rps=0.3,
        cache_ttl_seconds=3600,
        notes=(
            "Offers from the daily КЗП price file (staples only, with validity and "
            "Карта Благодаря prices); FlippingBook brochures from brochuresdata.json. "
            "2 requests per run."
        ),
    )
    chains = ("tmarket",)

    async def promotions(self) -> AsyncIterator[PromoItem]:
        res = await self.fetch(KZP_URL)
        if not res.ok:
            return
        items = parse_kzp_csv(res.text)
        if not items:
            self.degraded = True
        for item in items:
            yield item

    async def brochures(self) -> AsyncIterator[BrochureItem]:
        res = await self.fetch(brochures_url())
        if not res.ok:
            return
        items = parse_brochures(res.text)
        if not items and not res.text.lstrip().startswith("["):
            self.degraded = True
        for item in items:
            yield item
