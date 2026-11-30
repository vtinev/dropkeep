"""OLX.bg adapter.

OLX.bg is a React SPA (not Next.js) that server-renders each page and embeds
its full Apollo/Redux state as a JS string literal:

    window.__PRERENDERED_STATE__ = "{\"listing\":{\"listing\":{...}}}";

That JSON blob contains every field the page displays (title, price,
description, photos, location, seller, timestamps) for every ad on the page,
keyed exactly the same way on search-result pages (`listing.listing.ads[]`)
and single-ad pages (`ad.ad`). It is far more complete and stable than
scraping the rendered HTML, so this adapter parses that blob instead of using
CSS selectors.

Plain httpx gets a 403 from OLX; curl_cffi with Chrome TLS impersonation
(the `http` tier) returns 200, so `default_tier` stays HTTP rather than FEED.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any
from urllib.parse import quote_plus

from loguru import logger

from pricewatch.adapters.base import BaseAdapter, SourceSpec
from pricewatch.core.enums import Condition, FetchTier, ListingKind, SourceKind
from pricewatch.core.schemas import Filters, RawItem
from pricewatch.scraping import parse as P

_STATE_RE = re.compile(r'window\.__PRERENDERED_STATE__\s*=\s*"(.*?)";\s*(?:\n|<)', re.DOTALL)

_CONDITION_MAP = {
    "ново": Condition.NEW,
    "използвано": Condition.USED,
}


def _extract_state(html: str) -> dict[str, Any] | None:
    """Pull `window.__PRERENDERED_STATE__` out of the page: it's a JSON
    document that was JSON-encoded a second time to be safe inside a JS string
    literal, so it needs decoding twice."""
    match = _STATE_RE.search(html)
    if not match:
        return None
    try:
        once = json.loads('"' + match.group(1) + '"')
        return json.loads(once)
    except (json.JSONDecodeError, ValueError) as exc:
        logger.debug("olx: failed to decode __PRERENDERED_STATE__: {}", exc)
        return None


def _parse_created(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


class OlxAdapter(BaseAdapter):
    spec = SourceSpec(
        country="BG",
        slug="olx",
        name="OLX.bg",
        kind=SourceKind.MARKETPLACE,
        base_url="https://www.olx.bg",
        default_tier=FetchTier.HTTP,
        rate_limit_rps=0.2,
        schedule_minutes=60,
        cache_ttl_seconds=1800,
        notes="Server-rendered React app; scraped via window.__PRERENDERED_STATE__, not HTML selectors.",
    )
    listing_kind = ListingKind.SECONDHAND

    def _ad_to_item(self, ad: dict[str, Any]) -> RawItem | None:
        url = ad.get("url")
        title = ad.get("title")
        if not url or not title:
            return None
        url = P.canonical_url(url)

        price_block = ad.get("price") or {}
        regular = price_block.get("regularPrice") or {}
        amount = regular.get("value")
        currency = regular.get("currencyCode")
        if amount is None and price_block.get("displayValue"):
            # Free/budget/exchange ads have no regularPrice; fall back to the
            # human-readable string so parse_price can still try.
            amount = price_block["displayValue"]
        price, currency = P.parse_price(amount, currency or "BGN")

        location = ad.get("location") or {}
        loc_parts = [
            location.get("cityName"),
            location.get("districtName"),
        ]
        loc_str = ", ".join(p for p in loc_parts if p) or None

        photos = ad.get("photos") or []
        image = photos[0] if photos else None

        condition_raw = str(ad.get("itemCondition") or "").strip().lower()
        condition = _CONDITION_MAP.get(condition_raw, Condition.USED)

        contact = ad.get("contact") or {}
        user = ad.get("user") or {}
        seller = contact.get("name") or user.get("name")

        return RawItem(
            external_id=str(ad.get("id")),
            url=url,
            title=str(title),
            price=price,
            currency=currency,
            image_url=image,
            images=[p for p in photos if p],
            description=P.clean_text(ad.get("description"), 8000),
            seller=seller,
            condition=condition,
            in_stock=bool(ad.get("isActive", True)),
            posted_at=_parse_created(ad.get("createdTime")),
            location=loc_str,
            city=location.get("cityName"),
            district=location.get("districtName"),
            lat=(ad.get("map") or {}).get("lat"),
            lon=(ad.get("map") or {}).get("lon"),
            attrs={"olx_status": ad.get("status")} if ad.get("status") else {},
        )

    def _search_url(self, query: str, page: int) -> str:
        q = quote_plus(query or "")
        url = f"{self.spec.base_url}/ads/q-{q}/"
        if page > 1:
            url += f"?page={page}"
        return url

    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        seen: set[str] = set()
        count = 0
        pages = max(1, min(filters.max_pages, 5))
        for page in range(1, pages + 1):
            url = self._search_url(query, page)
            result = await self.fetch(url)
            if not result.ok:
                if result.blocked:
                    logger.warning("olx: blocked fetching {}", url)
                break
            state = _extract_state(result.text)
            listing = ((state or {}).get("listing") or {}).get("listing") or {}
            ads = listing.get("ads")
            if ads is None:
                # Page fetched fine but the state blob is gone/restructured -
                # that's a redesign, not "no results" (an empty `ads: []` is
                # a legitimate zero-results page and should not flag degraded).
                self.degraded = True
                logger.warning("olx: no __PRERENDERED_STATE__.listing.listing.ads found on {}", url)
                break
            if not ads:
                break
            for ad in ads:
                item = self._ad_to_item(ad)
                if item is None or item.external_id in seen:
                    continue
                seen.add(item.external_id)
                yield item
                count += 1
                if count >= filters.limit:
                    return

    async def fetch_item(self, url: str) -> RawItem | None:
        result = await self.fetch(url, ttl=0)
        if not result.ok:
            return None
        state = _extract_state(result.text)
        ad = ((state or {}).get("ad") or {}).get("ad")
        if not ad:
            self.degraded = True
            return None
        return self._ad_to_item(ad)
