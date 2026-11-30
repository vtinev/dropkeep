"""METRO Bulgaria (metro.bg, cash & carry): promoted articles and catalogues.

Verified against the live sites, 2026-10:

* www.metro.bg's home page sits behind an Akamai bot challenge and lists no
  products anyway. The online shop's own JSON APIs on **shop.metro.bg** answer
  plain (TLS-impersonated) requests without a session:

  - ``/searchdiscover/articlesearch/search?storeId=00010&country=BG&language=bg-BG
    &query=*&filter=promotion:true&rows=100&page=N`` -> ``resultIds`` (variant ids
    such as ``BTY-X3486380032``), ``amount`` and ``totalPages``. ~370 promoted
    articles in 2026-10, 659 (seven pages) by 2026-11.
  - ``/evaluate.article.v1/betty-variants?storeIds=00010&country=BG&locale=bg-BG
    &ids=..&ids=..`` -> article details per store (max 40 ids per call): name,
    brand, image, category paths and ``sellingPriceInfo`` with the VAT-inclusive
    ``grossPrice``, the regular ``grossStrikeThrough`` and the promotion window
    in ``promotionLabels.promotion.start/end`` (UTC). ``summaryDnrInfo`` holds
    "buy more, pay less" tiers.

  Prices are store-specific; store 00010 (METRO Sofia 1) is used. Articles
  that only carry a voucher (no promotion label) are skipped.
* Catalogues: the brochure page's widget calls
  ``components.me-catalogues.metronom.com/api/catalog-filter?feeds=metro-blghariia
  &collection_id=6377&metatags[]=channel=website`` -> name, viewer URL
  (catalogues.metro.bg, a Publitas custom domain), cover, validFrom/validTo.
  Publitas ``data.json`` adds the PDF link and page count for the newest few.
* Brochure products: the catalogues carry many products the shop's promotion
  search never lists (about half of the weekly food and fish brochures). The
  PDFs have a real text layer, so `promos.brochure_extract` reads them with
  `_metro_brochure` (positions, no model), once per PDF.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from loguru import logger

from pricewatch.adapters import _metro_brochure
from pricewatch.adapters._dates import SOFIA
from pricewatch.adapters._promo import ChainAdapter
from pricewatch.adapters.base import SourceSpec
from pricewatch.adapters.promo_billa import parse_publitas_data, publitas_data_url
from pricewatch.core.enums import SourceKind
from pricewatch.promos.schemas import BrochureItem, PromoItem
from pricewatch.scraping import parse as P

if TYPE_CHECKING:
    from pricewatch.core.models import Brochure

BASE = "https://www.metro.bg"
SHOP = "https://shop.metro.bg"
STORE_ID = "00010"
ROWS = 100
# Safety cap only; the count grows with seasonal ranges (659 articles in 2026-11).
MAX_PAGES = 20
BATCH = 40  # the variants API rejects more than 40 ids per call
MAX_PUBLITAS = 8
CATALOG_API = (
    "https://components.me-catalogues.metronom.com/api/catalog-filter?resolution=600"
    "&feeds=metro-blghariia&collection_id=6377&metatags[]=channel=website"
)
# Category trees that duplicate the merchandise tree; prefer the real one.
_SECONDARY_TREES = ("ownBrands", "bigCustomerBasket")


def search_url(page: int, store_id: str = STORE_ID) -> str:
    return (
        f"{SHOP}/searchdiscover/articlesearch/search?storeId={store_id}&language=bg-BG"
        f"&country=BG&query=*&rows={ROWS}&page={page}&filter=promotion%3Atrue"
    )


def variants_url(ids: list[str], store_id: str = STORE_ID) -> str:
    query = "&".join(f"ids={i}" for i in ids)
    return (
        f"{SHOP}/evaluate.article.v1/betty-variants?storeIds={store_id}&country=BG"
        f"&locale=bg-BG&{query}&details=false"
    )


def _load(text: str | dict) -> Any:
    if isinstance(text, dict):
        return text
    try:
        return json.loads(text)
    except ValueError:
        return None


def parse_search(text: str | dict) -> tuple[list[str], int]:
    """(variant ids on this page, total pages)."""
    data = _load(text)
    if not isinstance(data, dict):
        return [], 0
    ids = [i for i in data.get("resultIds") or [] if isinstance(i, str)]
    return ids, P.to_int(data.get("totalPages")) or 0


def _local_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        return moment.date()
    return moment.astimezone(SOFIA).date()


def _category(categories: list[dict]) -> str | None:
    if not categories:
        return None
    for cat in categories:
        level_ids = [lvl.get("id") for lvl in cat.get("levels") or []]
        if not any(t in level_ids for t in _SECONDARY_TREES):
            return cat.get("name")
    return categories[0].get("name")


def _tiers(spi: dict) -> str | None:
    dnr = spi.get("summaryDnrInfo") or {}
    levels = dnr.get("levels") or {}
    steps = []
    for qty, level in sorted(levels.items(), key=lambda kv: P.to_float(kv[0]) or 0):
        q = P.to_int(P.to_float(qty))
        gross = level.get("finalSingleGrossPrice")
        if q and q > 1 and gross:
            steps.append(f"от {q} бр. {gross} €")
    if not steps:
        return None
    name = (dnr.get("name") or "").strip()
    return f"{name}: {', '.join(steps)}" if name else ", ".join(steps)


def parse_variants(text: str | dict, store_id: str = STORE_ID) -> list[PromoItem]:
    data = _load(text)
    result = (data or {}).get("result") if isinstance(data, dict) else None
    out: list[PromoItem] = []
    for article_id, article in (result or {}).items():
        for variant_no, variant in (article.get("variants") or {}).items():
            for bundle_no, bundle in (variant.get("bundles") or {}).items():
                item = _bundle_item(article_id, variant_no, bundle_no, bundle, store_id)
                if item:
                    out.append(item)
    return out


def _bundle_item(
    article_id: str, variant_no: str, bundle_no: str, bundle: dict, store_id: str
) -> PromoItem | None:
    store = (bundle.get("stores") or {}).get(store_id) or {}
    spi = store.get("sellingPriceInfo") or {}
    promo = (spi.get("promotionLabels") or {}).get("promotion")
    price = P.to_float(spi.get("grossPrice"))
    if not promo or not price:
        return None  # voucher-only or not on promotion in this store
    old_price = P.to_float(spi.get("grossStrikeThrough"))
    title = P.clean_text(bundle.get("description"))
    if not title:
        return None
    brand_info = bundle.get("brandInfo") or {}
    brand = brand_info.get("displayBrandName") or bundle.get("brandName")
    if brand and brand.upper() == "NO BRAND":
        brand = None
    size = P.to_int(bundle.get("bundleSize"))
    applied = spi.get("appliedPromotionInfo") or {}
    bundle_id = (bundle.get("bundleId") or {}).get("bettyBundleId") or (
        f"{article_id}{variant_no}{bundle_no}"
    )
    valid_from = _local_date(promo.get("start") or applied.get("startTime"))
    campaign = applied.get("name") or (valid_from.isoformat() if valid_from else "promo")
    return PromoItem(
        chain="metro",
        external_id=f"{bundle_id}-{campaign}",
        title=title,
        url=f"{SHOP}/shop/pv/{article_id}/{variant_no}/{bundle_no}",
        image_url=bundle.get("imageUrl") or None,
        price=price,
        old_price=old_price,
        currency=spi.get("currency") or "EUR",
        unit=f"{size} бр." if size and size > 1 else None,
        brand=brand,
        description=_tiers(spi),
        raw_category=_category(bundle.get("categories") or []),
        valid_from=valid_from,
        valid_to=_local_date(promo.get("end") or applied.get("endTime")),
        raw={
            "store_id": store_id,
            "promo_id": applied.get("name"),
            "net_price": spi.get("netPrice"),
        },
    )


def parse_catalogs(text: str | dict) -> list[BrochureItem]:
    data = _load(text)
    out: list[BrochureItem] = []
    for item in (data or {}).get("items") or [] if isinstance(data, dict) else []:
        url, name = item.get("url"), P.clean_text(item.get("name"))
        if not url or not name or not item.get("id"):
            continue
        valid_to = _local_date(item.get("validTo"))
        out.append(
            BrochureItem(
                chain="metro",
                external_id=str(item["id"]),
                title=name,
                url=url,
                cover_url=item.get("previewUrl") or None,
                valid_from=_local_date(item.get("validFrom")),
                valid_to=valid_to,
            )
        )
    return out


class MetroPromoAdapter(ChainAdapter):
    spec = SourceSpec(
        country="BG",
        slug="promo_metro",
        name="METRO offers",
        kind=SourceKind.CHAIN,
        base_url=BASE,
        schedule_minutes=360,
        rate_limit_rps=0.5,
        cache_ttl_seconds=3600,
        notes=(
            "Promoted articles from the shop.metro.bg search + variants JSON APIs "
            f"(store {STORE_ID}, VAT-inclusive prices); catalogues from METRO's catalogue "
            "API with Publitas details. About 15 requests for offers, up to 9 for brochures."
        ),
    )
    chains = ("metro",)
    extract_brochure_items = True
    brochure_reader = "text"
    # The long-running HoReCa catalogue is ~100 MB (124 pages).
    brochure_pdf_max_bytes = 200 * 1024 * 1024

    def brochure_text_items(self, brochure: Brochure, pdf: bytes) -> tuple[list[PromoItem], int]:
        pages = _metro_brochure.pdf_pages(pdf)
        items = _metro_brochure.brochure_items(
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
        first = await self.fetch(search_url(1))
        if not first.ok:
            return
        ids, pages = parse_search(first.text)
        if pages > MAX_PAGES:
            logger.warning("metro: {} result pages, reading only {}", pages, MAX_PAGES)
        for page in range(2, min(pages, MAX_PAGES) + 1):
            res = await self.fetch(search_url(page))
            if res.ok:
                ids += parse_search(res.text)[0]
        ids = list(dict.fromkeys(ids))
        seen: set[str] = set()
        produced = 0
        for start in range(0, len(ids), BATCH):
            res = await self.fetch(variants_url(ids[start : start + BATCH]))
            if not res.ok:
                continue
            for item in parse_variants(res.text):
                if item.external_id in seen:
                    continue
                seen.add(item.external_id)
                produced += 1
                yield item
        # Ids but no parsable articles, or a search answer without ids at all: drift.
        if (ids and not produced) or (not ids and "resultIds" not in first.text):
            self.degraded = True

    async def brochures(self) -> AsyncIterator[BrochureItem]:
        res = await self.fetch(CATALOG_API)
        if not res.ok:
            return
        items = parse_catalogs(res.text)
        if not items and '"items"' not in res.text:
            self.degraded = True
        # Enrich the newest catalogues with the PDF and page count.
        newest = sorted(items, key=lambda b: b.valid_from or date.min, reverse=True)
        enrich = {b.external_id for b in newest[:MAX_PUBLITAS]}
        for item in items:
            if item.external_id in enrich:
                detail = await self.fetch(publitas_data_url(item.url))
                extra = parse_publitas_data(detail.text, "metro") if detail.ok else None
                if extra and extra.external_id == item.external_id:
                    item.pdf_url = extra.pdf_url
                    item.page_count = extra.page_count
            yield item
