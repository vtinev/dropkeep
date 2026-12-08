"""eBay marketplace adapter.

Two independent paths, chosen automatically:

  1. **Browse API** (used when the source's App ID and Cert ID settings are
     set, or `PW_EBAY_CLIENT_ID` / `PW_EBAY_CLIENT_SECRET` as a fallback): a `client_credentials` OAuth token is exchanged against
     `https://api.ebay.com/identity/v1/oauth2/token` and cached in memory
     until it expires, then `GET /buy/browse/v1/item_summary/search` and
     `GET /buy/browse/v1/item/get_item_by_legacy_id` are used. This is
     eBay's documented, stable, free-tier JSON contract - not scraped, so it
     was not (and does not need to be) re-verified against live HTML.
  2. **Public search HTML fallback** (used when no credentials are
     configured - the case in this environment, no eBay dev account here):
     scrapes `https://www.ebay.com/sch/i.html?_nkw=...`.

Recon notes (curl_cffi impersonate="chrome131", verified live 2026-08-13):

  - `/sch/i.html?_nkw=...` succeeded (HTTP 200, real results, 62 cards) on
    one of three attempts; the other two (including a plain homepage GET)
    came back HTTP 403 with eBay's generic edge/WAF error page. eBay's
    search endpoint is noticeably more aggressive than Amazon's about
    blocking this IP/fingerprint, apparently per-request rather than
    session-based. Selectors below are confirmed against the HTML that DID
    come through (62 `li.s-card` cards, 60 parsed cleanly - the 2 rejected
    were a "Shop on eBay" house ad and one card missing a price).
  - eBay's result markup has moved on from the classic `s-item` classes to
    `s-card` (e.g. `li.s-card`, `.s-card__title`, `.s-card__price`,
    `.s-card__subtitle`, `.s-card__attribute-row`, `a.s-card__link`).
    Confirmed selectors, verified against real cards:
      * container: `li.s-card[data-listingid]`
      * title: `.s-card__title .su-styled-text` (avoids the visually-hidden
        "Opens in a new window or tab" a11y span that plain `.text()` on
        `.s-card__title` would otherwise concatenate in)
      * price: `.s-card__price` -> e.g. "EUR 221.46"
      * condition: NOT reliably `.s-card__subtitle` alone - on store-seller
        listings that class holds the shop name instead (e.g. "Roberts
        Camera - Photo Industry Leader since 1957!") and the condition
        ("Good - Refurbished ·") is a plain sibling span with no
        distinguishing class. Verified fix: scan every `.su-styled-text`
        span in the card, split each on `·`, and match whole tokens against
        eBay's known condition vocabulary (`_CONDITION_TOKENS`) - checked
        against both card shapes ("Pre-Owned · Nikon COOLPIX · Compact" and
        the store-listing shape above).
      * seller / location / shipping: all live as sibling
        `.s-card__attribute-row` nodes with no distinguishing class, so they
        are classified by text pattern (`"Located in "` prefix for
        location, `"% positive"` for seller, `"delivery"`/`"shipping"` for
        shipping cost) - matched against real rows:
        "Located in United States", "robertscamera 99.8% positive
        (296.8K)", "+EUR 123.62 delivery".
      * image: plain `img[src]` inside the card - checked both an
        `loading=eager` (above-the-fold) and a `loading=lazy` card; both had
        a real CDN URL in `src`, not a placeholder, so no `data-src`
        fallback juggling was needed.
  - `/itm/<id>` item detail pages were attempted twice (once with a
    search-page referer) and got HTTP 403 both times - could not verify the
    HTML fallback for `fetch_item` live. That path is implemented against
    the shared `extract_jsonld_product` helper (schema.org Product/Offer is
    close to universal on e-commerce PDPs) but is UNVERIFIED for eBay
    specifically; it fails safe (`degraded = True`, returns `None`) if no
    structured data is found rather than guessing at selectors.
"""

from __future__ import annotations

import base64
import re
import time
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote

from loguru import logger
from selectolax.lexbor import LexborNode as Node

from dropkeep.adapters._dates import posted_date
from dropkeep.adapters.base import BaseAdapter, SourceSpec
from dropkeep.core.enums import Condition, FetchTier, ListingKind, SourceKind
from dropkeep.core.schemas import Filters, RawItem
from dropkeep.packs.schema import SettingField
from dropkeep.scraping import parse as P

TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"  # noqa: S105 - token endpoint URL
SEARCH_API_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
ITEM_BY_LEGACY_ID_URL = "https://api.ebay.com/buy/browse/v1/item/get_item_by_legacy_id"
OAUTH_SCOPE = "https://api.ebay.com/oauth/api_scope"

_ITEM_ID_RE = re.compile(r"/itm/(?:[^/?]+/)?(\d+)")

# eBay's own condition vocabulary (Browse API `condition` field and the
# dot-separated card subtitle use the same phrases). Matched as a whole
# normalised token, never a substring - "new" must not fire on "New York".
_CONDITION_TOKENS: dict[str, Condition] = {
    "brand new": Condition.NEW,
    "new": Condition.NEW,
    "new (other)": Condition.NEW,
    "new other": Condition.NEW,
    "new with defects": Condition.NEW,
    "new with tags": Condition.NEW,
    "new without tags": Condition.NEW,
    "open box": Condition.NEW,
    "pre-owned": Condition.USED,
    "used": Condition.USED,
    "very good": Condition.USED,
    "good": Condition.USED,
    "acceptable": Condition.USED,
    "for parts or not working": Condition.USED,
    "good - refurbished": Condition.REFURBISHED,
    "excellent - refurbished": Condition.REFURBISHED,
    "certified - refurbished": Condition.REFURBISHED,
    "certified refurbished": Condition.REFURBISHED,
    "seller refurbished": Condition.REFURBISHED,
    "manufacturer refurbished": Condition.REFURBISHED,
}


def _extract_item_id(url: str) -> str | None:
    match = _ITEM_ID_RE.search(url)
    return match.group(1) if match else None


def _condition_from_label(text: str | None) -> Condition:
    """Match a single condition label (Browse API `condition`, or schema.org
    `itemCondition`) against eBay's known vocabulary."""
    if not text:
        return Condition.UNKNOWN
    key = text.strip().lower().removeprefix("https://schema.org/").removesuffix("condition")
    if key in _CONDITION_TOKENS:
        return _CONDITION_TOKENS[key]
    if "refurb" in key:
        return Condition.REFURBISHED
    if "new" in key:
        return Condition.NEW
    if "used" in key:
        return Condition.USED
    return Condition.UNKNOWN


def _condition_from_card(card: Node) -> Condition:
    """Search cards mix the condition into one of several differently-classed
    `.su-styled-text` spans depending on whether the listing also shows a
    shop name (verified: `.s-card__subtitle` alone is NOT reliable - on
    store listings it holds the shop name instead, pushing the condition
    into a plain sibling span). Scan every span and match whole
    `·`-separated tokens against the known vocabulary instead."""
    for node in card.css(".su-styled-text"):
        text = P.text_of(node)
        if not text:
            continue
        for token in text.split("·"):
            condition = _CONDITION_TOKENS.get(token.strip().lower())
            if condition is not None:
                return condition
    return Condition.UNKNOWN


class EbayAdapter(BaseAdapter):
    spec = SourceSpec(
        slug="ebay",
        name="eBay",
        kind=SourceKind.MARKETPLACE,
        base_url="https://www.ebay.com",
        country="US",
        default_tier=FetchTier.HTTP,
        rate_limit_rps=0.2,  # 1 request / 5s
        schedule_minutes=120,
        cache_ttl_seconds=1800,
        settings=[
            SettingField(
                id="client_id",
                label="App ID (client ID)",
                hint="From a free eBay developer account. With both keys, searches use the "
                "official Browse API instead of the public search page.",
            ),
            SettingField(id="client_secret", label="Cert ID (client secret)", type="secret"),
        ],
        notes=(
            "Uses the Browse API when its App ID and Cert ID are set, otherwise "
            "scrapes /sch/i.html. HTML search selectors verified live; the HTML "
            "fetch_item fallback (JSON-LD based) was not - eBay 403'd both item-page "
            "probes during recon."
        ),
    )
    listing_kind = ListingKind.SECONDHAND
    marketplace_id = "EBAY_US"

    def __init__(self) -> None:
        super().__init__()
        self._token: str | None = None
        self._token_expiry: float = 0.0

    @property
    def _has_credentials(self) -> bool:
        return bool(self.setting("client_id") and self.setting("client_secret"))

    # -- OAuth ------------------------------------------------------------
    async def _get_token(self) -> str | None:
        if not self._has_credentials:
            return None
        if self._token and time.monotonic() < self._token_expiry:
            return self._token

        basic = base64.b64encode(
            f"{self.setting('client_id')}:{self.setting('client_secret')}".encode()
        ).decode()
        result = await self.fetch(
            TOKEN_URL,
            tier=FetchTier.FEED,
            method="POST",
            use_cache=False,
            headers={
                "Authorization": f"Basic {basic}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={"grant_type": "client_credentials", "scope": OAUTH_SCOPE},
        )
        if not result.ok:
            logger.warning("ebay: OAuth token exchange failed (status={})", result.status)
            return None
        try:
            payload = result.json()
            token = payload["access_token"]
            expires_in = int(payload.get("expires_in", 7200))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            logger.warning("ebay: OAuth token response unparseable: {}", exc)
            return None

        self._token = token
        self._token_expiry = time.monotonic() + expires_in - 60  # refresh a bit early
        return token

    def _api_headers(self, token: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "X-EBAY-C-MARKETPLACE-ID": self.marketplace_id,
            "Accept": "application/json",
        }

    # -- search -------------------------------------------------------------
    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        token = await self._get_token()
        if token:
            async for item in self._search_api(query, filters, token):
                yield item
            return
        async for item in self._search_html(query, filters):
            yield item

    async def _search_api(self, query: str, filters: Filters, token: str) -> AsyncIterator[RawItem]:
        limit = max(1, min(filters.limit or 20, 50))
        url = f"{SEARCH_API_URL}?q={quote(query)}&limit={limit}"
        result = await self.fetch(url, tier=FetchTier.FEED, headers=self._api_headers(token))
        if not result.ok:
            logger.info("ebay: browse api search failed for {!r} (status={})", query, result.status)
            return
        try:
            payload = result.json()
        except ValueError as exc:
            logger.warning("ebay: browse api search returned unparseable JSON: {}", exc)
            return
        for entry in payload.get("itemSummaries") or []:
            item = _raw_item_from_api(entry)
            if item is not None:
                yield item

    async def _search_html(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        url = f"{self.spec.base_url}/sch/i.html?_nkw={quote(query)}"
        result = await self.fetch(url)
        if not result.ok:
            # A failed fetch is an error, not a search with no results.
            what = "blocked by the site's anti-bot check" if result.blocked else "search failed"
            raise RuntimeError(f"ebay: {what} (HTTP {result.status}: {result.error})")

        tree = P.parse_html(result.text)
        cards = tree.css("li.s-card")
        if not cards:
            self.degraded = True
            logger.warning("ebay: no s-card results for {!r}, markup may have changed", query)
            return

        limit = max(1, filters.limit or 20)
        yielded = 0
        for card in cards:
            if yielded >= limit:
                break
            item = _raw_item_from_html_card(card, self.spec.base_url)
            if item is None:
                continue
            yield item
            yielded += 1

        if yielded == 0:
            # Cards existed but none had the fields we need - selectors likely stale.
            self.degraded = True

    # -- single item ----------------------------------------------------
    async def fetch_item(self, url: str) -> RawItem | None:
        legacy_id = _extract_item_id(url)
        token = await self._get_token()
        if token and legacy_id:
            item = await self._get_item_api(legacy_id, token)
            if item is not None:
                return item

        result = await self.fetch(url)
        if not result.ok:
            logger.info("ebay: fetch_item failed for {} (status={})", url, result.status)
            return None

        tree = P.parse_html(result.text)
        product = P.extract_jsonld_product(tree)
        if not product:
            self.degraded = True
            logger.warning(
                "ebay: no structured data found for {} (selectors unverified for this path)", url
            )
            return None

        price, currency = P.parse_price(product.get("price"), product.get("currency") or "USD")
        return RawItem(
            external_id=legacy_id or product.get("sku") or P.id_from_url(url),
            url=P.canonical_url(url),
            title=product["title"],
            price=price,
            currency=currency,
            image_url=product.get("image"),
            description=P.clean_text(product.get("description"), limit=2000),
            condition=_condition_from_label(product.get("condition")),
            in_stock=P.jsonld_in_stock(product.get("availability") or ""),
        )

    async def _get_item_api(self, legacy_id: str, token: str) -> RawItem | None:
        url = f"{ITEM_BY_LEGACY_ID_URL}?legacy_item_id={legacy_id}"
        result = await self.fetch(url, tier=FetchTier.FEED, headers=self._api_headers(token))
        if not result.ok:
            logger.info(
                "ebay: browse api get_item failed for {} (status={})", legacy_id, result.status
            )
            return None
        try:
            payload = result.json()
        except ValueError as exc:
            logger.warning("ebay: browse api get_item returned unparseable JSON: {}", exc)
            return None
        return _raw_item_from_api(payload)

    async def suggest_from_url(self, url: str) -> RawItem | None:
        return await self.fetch_item(url)


# --------------------------------------------------------------------------
# Shared payload -> RawItem mapping (Browse API summary and full item share
# the same field names for everything used here).
# --------------------------------------------------------------------------
def _raw_item_from_api(data: dict[str, Any]) -> RawItem | None:
    title = data.get("title")
    item_id = data.get("legacyItemId") or data.get("itemId")
    item_url = data.get("itemWebUrl")
    if not title or not item_id or not item_url:
        return None

    price_obj = data.get("price") or {}
    price = P.to_float(price_obj.get("value"))
    currency = price_obj.get("currency") or "USD"

    image = (data.get("image") or {}).get("imageUrl")
    condition = _condition_from_label(data.get("condition"))

    seller = (data.get("seller") or {}).get("username")
    location = (data.get("itemLocation") or {}).get("country")

    shipping = None
    shipping_options = data.get("shippingOptions") or []
    if shipping_options:
        shipping = P.to_float((shipping_options[0].get("shippingCost") or {}).get("value"))

    in_stock = True
    for availability in data.get("estimatedAvailabilities") or []:
        status = str(availability.get("estimatedAvailabilityStatus") or "").upper()
        if status == "OUT_OF_STOCK":
            in_stock = False

    return RawItem(
        external_id=str(item_id),
        posted_at=posted_date(data.get("itemCreationDate") or data.get("itemOriginDate")),
        url=P.canonical_url(item_url),
        title=title,
        price=price,
        currency=currency,
        image_url=image,
        seller=seller,
        condition=condition,
        in_stock=in_stock,
        shipping=shipping,
        location=location,
        attrs={"item_id": data.get("itemId") or str(item_id)},
    )


def _raw_item_from_html_card(card: Node, base_url: str) -> RawItem | None:
    listing_id = card.attributes.get("data-listingid")
    title_node = card.css_first(".s-card__title .su-styled-text")
    price_text = P.select_text(card, ".s-card__price")
    link = card.css_first("a.s-card__link")
    if not listing_id or not title_node or not price_text or link is None:
        return None

    title = P.text_of(title_node)
    if not title or "shop on ebay" in title.lower():
        return None

    href = link.attributes.get("href")
    item_url = P.absolute_url(base_url, href) or href
    if not item_url:
        return None

    price, currency = P.parse_price(price_text, "USD")
    image = P.select_attr(card, "img", "src")
    condition = _condition_from_card(card)

    seller = None
    location = None
    shipping = None
    for row in card.css(".s-card__attribute-row"):
        text = P.text_of(row)
        if not text:
            continue
        lowered = text.lower()
        if lowered.startswith("located in "):
            location = text[len("located in ") :].strip()
        elif "% positive" in lowered and seller is None:
            seller = text.split(" ")[0].strip() or None
        elif ("delivery" in lowered or "shipping" in lowered) and shipping is None:
            shipping, _ = P.parse_price(text, currency)

    return RawItem(
        external_id=listing_id,
        url=P.canonical_url(item_url),
        title=title,
        price=price,
        currency=currency,
        image_url=image,
        seller=seller,
        condition=condition,
        location=location,
        shipping=shipping,
        in_stock=True,
        attrs={"listing_id": listing_id},
    )
