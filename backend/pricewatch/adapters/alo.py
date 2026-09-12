"""ALO.bg property listings adapter (server-rendered HTML)."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from urllib.parse import urljoin

from selectolax.parser import HTMLParser

from pricewatch.adapters.base import BaseAdapter, SourceSpec
from pricewatch.core.enums import Condition, FetchTier, ListingKind, SourceKind
from pricewatch.core.schemas import Filters, RawItem
from pricewatch.scraping import parse as P

_TYPE_PATH = {
    "apartment": "apartamenti-stai",
    "house": "kashti",
    "land": "partseli",
    "plot": "partseli",
    "shop": "magazini",
}
_NUM = re.compile(r"[\d\s.,]+")


class AloBgAdapter(BaseAdapter):
    spec = SourceSpec(
        slug="alo",
        name="ALO.bg",
        kind=SourceKind.REAL_ESTATE,
        base_url="https://www.alo.bg",
        default_tier=FetchTier.HTTP,
        rate_limit_rps=0.15,
        schedule_minutes=240,
        cache_ttl_seconds=1800,
        notes="Server-rendered Bulgarian property classifieds; supports apartments, houses, land and shops.",
    )
    listing_kind = ListingKind.REAL_ESTATE

    def _url(self, filters: Filters, page: int = 1) -> str:
        path = _TYPE_PATH.get(filters.property_type or "", "")
        url = (
            f"{self.spec.base_url}/obiavi/imoti-prodajbi/{path}/"
            if path
            else f"{self.spec.base_url}/obiavi/imoti-prodajbi/"
        )
        return f"{url}?p={page}" if page > 1 else url

    @staticmethod
    def _number(text: str | None) -> float | None:
        if not text:
            return None
        m = _NUM.search(text.replace("\xa0", " "))
        if not m:
            return None
        raw = m.group(0).replace(" ", "")
        if "," in raw and "." in raw:
            raw = (
                raw.replace(".", "").replace(",", ".")
                if raw.rfind(",") > raw.rfind(".")
                else raw.replace(",", "")
            )
        elif "," in raw:
            raw = raw.replace(",", ".")
        try:
            return float(raw)
        except ValueError:
            return None

    def _item(self, node) -> RawItem | None:
        url = P.select_attr(node, "a", "href")
        title = P.select_text(node, ".listtop-item-title")
        if not url or not title:
            return None
        rows = {}
        for row in node.css(".ads-params-row"):
            key = P.select_text(row, ".ads-param-title").lower().rstrip(":")
            value = P.select_text(row, ".ads-params-single")
            if key and value:
                rows[key] = value
        price = self._number(rows.get("цена"))
        if price is None:
            return None
        area = self._number(rows.get("квадратура"))
        address = P.select_text(node, ".listtop-item-address")
        city, district = (
            (address.rsplit(",", 1)[-1].strip(), address.rsplit(",", 1)[0].strip())
            if "," in address
            else (address, None)
        )
        image = P.select_attr(node, ".listtop-image-img", "src")
        external = (node.attributes.get("id") or "").removeprefix("adrows_")
        return RawItem(
            external_id=external or P.id_from_url(url),
            url=P.canonical_url(urljoin(self.spec.base_url, url)),
            title=title,
            price=price,
            currency="EUR",
            image_url=P.absolute_url(self.spec.base_url, image),
            location=address,
            city=city,
            district=district,
            area_m2=area,
            property_type="apartment"
            if "апартамент" in rows.get("вид на имота", "").lower()
            else None,
            condition=Condition.UNKNOWN,
            in_stock=True,
            attrs={"alo_params": rows},
        )

    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        result = await self.fetch(self._url(filters), ttl=0)
        if not result.ok:
            return
        tree = HTMLParser(result.text)
        count = 0
        for node in tree.css(".listtop-item"):
            item = self._item(node)
            if item is None:
                continue
            if filters.city and filters.city.casefold() not in (item.city or "").casefold():
                continue
            if filters.min_price_eur and item.price < filters.min_price_eur:
                continue
            if filters.max_price_eur and item.price > filters.max_price_eur:
                continue
            yield item
            count += 1
            if count >= filters.limit:
                return
