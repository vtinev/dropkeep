"""Amazon retailer adapter (amazon.de, amazon.com).

Recon notes (verified live against amazon.de, 2026-08-13, curl_cffi
impersonate="chrome131"):

  - Plain `/dp/<ASIN>` product pages return HTTP 200 with full server-rendered
    HTML at the HTTP tier - no browser needed. No `application/ld+json` is
    published on these pages (checked, absent), so DOM selectors are the only
    option; `extract_meta` was also checked and Amazon does not emit
    og:title/og:image either, so it is a poor fallback.
  - Amazon uses SEVERAL different DOM shapes for the buy-box price depending
    on the ASIN/layout bucket. Two real ASINs were fetched and diffed:
      * B0CHXFCYCR (in stock): price lives in
        `#corePrice_feature_div .a-price .a-offscreen` -> "655,36€"
      * B0CHX1W1XY (no active offer / oos variant): `#corePrice_desktop` and
        `#apex_desktop` both EXIST but are empty - no `.a-offscreen` inside.
        A blind document-wide `.a-price .a-offscreen` selector would have
        wrongly picked up an unrelated price from the "customers also viewed"
        carousel further down the page, so that generic selector is
        deliberately NOT used - every price selector here is scoped to a
        known buy-box container (`#corePrice_feature_div`, `#corePrice_desktop`,
        `#apex_desktop`, `#buybox`), confirmed against both pages above.
  - Availability: `#availability span` text was "Auf Lager" (in stock) on the
    stocked ASIN. The out-of-stock-variant ASIN had no price and an empty
    availability span. `in_stock` is therefore derived from "a price was
    found", which matched both real pages correctly.
  - Seller/merchant: `.offer-display-feature-text-message` held "Amazon" on
    the stocked ASIN's buy-box (labelled "Versender / Verkäufer").
  - Image: `#landingImage` has both `src` and `data-old-hires` (larger)
    attributes with real CDN URLs on both pages.
  - Condition: buying-option rows carry `data-csa-c-buying-option-type`
    ("NEW" / "USED"); the first one in document order corresponds to the
    active/default buy-box in both pages checked.

  Search (`/s?k=...`) was NOT successfully verified: two attempts from this
  IP were served an Akamai `bm-verify` interstitial (HTTP 200, but a
  JS-challenge page, not results - see `_looks_like_challenge`). That page
  does NOT match the shared fetcher's `BLOCK_MARKERS`, so `FetchResult.ok`
  would be True even though there is nothing to parse; this adapter adds its
  own challenge sniff on top for that reason. Per the task's politeness
  budget, this adapter did not retry-loop against search to force a
  verification - `search()` is implemented against Amazon's long-stable,
  widely documented search result markup (`div[data-component-type=
  "s-search-result"]`, keyed by `data-asin`), but that markup was NOT
  confirmed live this session. It fails safe: zero matches -> `degraded =
  True` and an empty yield, never a crash or fabricated result.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator

from loguru import logger
from selectolax.parser import HTMLParser

from pricewatch.adapters.base import BaseAdapter, SourceSpec
from pricewatch.core.enums import Condition, FetchTier, SourceKind
from pricewatch.core.schemas import Filters, RawItem
from pricewatch.scraping import parse as P
from pricewatch.scraping.fetcher import default_headers

_ASIN_RE = re.compile(r"/(?:dp|gp/product|gp/aw/d|product)/([A-Z0-9]{10})(?:[/?]|$)")

# Buy-box price, tried in priority order; each is scoped to a known buy-box
# container so it can never pick up an unrelated price from a recommendation
# carousel elsewhere on the page (see B0CHX1W1XY note above).
_PRICE_SELECTOR = (
    "#corePrice_feature_div .a-price .a-offscreen"
    "||#corePrice_desktop .a-price .a-offscreen"
    "||#apex_desktop .a-price .a-offscreen"
    "||#buybox .a-price .a-offscreen"
    "||#priceblock_ourprice"
    "||#priceblock_dealprice"
    "||#priceblock_saleprice"
    "||#tp_price_block_total_price_ww .a-offscreen"
)

_SELLER_SELECTOR = ".offer-display-feature-text-message||#sellerProfileTriggerId||#bylineInfo"

_NEGATIVE_AVAILABILITY = (
    "nicht auf lager",
    "nicht verfügbar",
    "derzeit nicht",
    "currently unavailable",
    "out of stock",
    "temporarily out of stock",
)

# Challenge/interstitial markers Amazon serves with HTTP 200 that the shared
# fetcher's BLOCK_MARKERS does not catch (seen live on /s search only).
_CHALLENGE_MARKERS = ("bm-verify", "triggerinterstitialchallenge", "/_sec/verify")


def extract_asin(url: str) -> str | None:
    match = _ASIN_RE.search(url)
    return match.group(1) if match else None


def _looks_like_challenge(html: str) -> bool:
    head = html[:4000].lower()
    return any(marker in head for marker in _CHALLENGE_MARKERS)


def _leading_buying_option(tree: HTMLParser) -> str | None:
    node = tree.css_first("[data-csa-c-buying-option-type]")
    return node.attributes.get("data-csa-c-buying-option-type") if node else None


class AmazonAdapter(BaseAdapter):
    """Shared logic for every Amazon marketplace; subclasses set `spec`."""

    # Subclasses override.
    currency_hint: str = "EUR"
    accept_language: str = "de-DE,de;q=0.9,en;q=0.8"

    async def fetch(self, url: str, **kw):  # noqa: D102 - see BaseAdapter
        if "headers" not in kw:
            headers = default_headers(kw.get("referer"))
            headers["Accept-Language"] = self.accept_language
            kw["headers"] = headers
        return await super().fetch(url, **kw)

    # -- detail page --------------------------------------------------
    async def fetch_item(self, url: str) -> RawItem | None:
        asin = extract_asin(url)
        if not asin:
            logger.debug("amazon: could not extract ASIN from {}", url)
            return None

        result = await self.fetch(url)
        if not result.ok:
            logger.info("amazon: fetch failed for {} (status={})", url, result.status)
            return None
        if _looks_like_challenge(result.text):
            logger.warning("amazon: challenge page served for {}, backing off", url)
            self.degraded = True
            return None

        tree = P.parse_html(result.text)
        title = P.select_text(tree, "#productTitle||#title")
        if not title:
            # Fetch succeeded but the page shape did not match anything we
            # know - flag it rather than silently returning nothing.
            self.degraded = True
            logger.warning("amazon: #productTitle not found for {}, page redesign?", url)
            return None

        price_text = P.select_text(tree, _PRICE_SELECTOR)
        price, currency = P.parse_price(price_text or None, self.currency_hint)

        availability_text = P.select_text(tree, "#availability span||#availability").lower()
        in_stock = price is not None and not any(
            m in availability_text for m in _NEGATIVE_AVAILABILITY
        )

        seller = P.select_text(tree, _SELLER_SELECTOR) or None
        image = P.select_attr(tree, "#landingImage", "data-old-hires") or P.select_attr(
            tree, "#landingImage||#imgBlkFront", "src"
        )
        description = P.select_text(tree, "#feature-bullets||#productDescription")
        description = P.clean_text(description, limit=2000)

        buying_option = _leading_buying_option(tree)
        condition = Condition.UNKNOWN
        if buying_option == "USED":
            condition = Condition.USED
        elif buying_option == "NEW":
            condition = Condition.NEW
        elif price is not None:
            condition = Condition.NEW  # Amazon retail buy-box defaults to new

        return RawItem(
            external_id=asin,
            url=P.canonical_url(url),
            title=title,
            price=price,
            currency=currency,
            image_url=image,
            description=description,
            seller=seller,
            condition=condition,
            in_stock=in_stock,
            attrs={"asin": asin},
        )

    async def suggest_from_url(self, url: str) -> RawItem | None:
        return await self.fetch_item(url)

    # -- search (low frequency, conservative) --------------------------
    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        url = f"{self.spec.base_url}/s?k={query.replace(' ', '+')}"
        result = await self.fetch(url, escalate=True)
        if not result.ok:
            logger.info("amazon: search fetch failed for {!r} (status={})", query, result.status)
            return
        if _looks_like_challenge(result.text):
            logger.warning("amazon: search challenged for {!r}, backing off (not retrying)", query)
            self.degraded = True
            return

        tree = P.parse_html(result.text)
        cards = tree.css('div[data-component-type="s-search-result"][data-asin]')
        if not cards:
            # Either zero results or (more likely, given search was never
            # confirmed live) the markup has moved. Fail safe rather than
            # fabricate.
            self.degraded = True
            logger.warning("amazon: no search result cards matched for {!r}", query)
            return

        limit = max(1, filters.limit or 20)
        yielded = 0
        for card in cards:
            if yielded >= limit:
                break
            asin = card.attributes.get("data-asin") or ""
            if not asin:
                continue
            href = P.select_attr(
                card, "h2 a||a.a-link-normal.s-line-clamp-2||a.a-link-normal", "href"
            )
            item_url = P.absolute_url(self.spec.base_url, href)
            if not item_url:
                item_url = f"{self.spec.base_url}/dp/{asin}"
            title = P.select_text(card, "h2 span||h2 a span||h2")
            if not title:
                continue
            price_text = P.select_text(card, ".a-price .a-offscreen")
            price, currency = P.parse_price(price_text or None, self.currency_hint)
            image = P.select_attr(card, "img.s-image", "src")
            yield RawItem(
                external_id=asin,
                url=P.canonical_url(item_url),
                title=title,
                price=price,
                currency=currency,
                image_url=image,
                in_stock=price is not None,
                condition=Condition.NEW,
                attrs={"asin": asin},
            )
            yielded += 1


class AmazonDEAdapter(AmazonAdapter):
    currency_hint = "EUR"
    accept_language = "de-DE,de;q=0.9,en;q=0.8"
    spec = SourceSpec(
        slug="amazon_de",
        name="Amazon.de",
        kind=SourceKind.RETAILER,
        base_url="https://www.amazon.de",
        country="DE",
        default_tier=FetchTier.HTTP,
        rate_limit_rps=0.1,  # 1 request / 10s - be very polite
        schedule_minutes=360,
        cache_ttl_seconds=3600,
        notes=(
            "fetch_item verified live (curl_cffi/chrome131, HTTP tier, no browser "
            "needed). search() is conservative and self-degrades on block; not "
            "confirmed live this session (Akamai bm-verify interstitial)."
        ),
        config={"currency": "EUR"},
    )


class AmazonComAdapter(AmazonAdapter):
    currency_hint = "USD"
    accept_language = "en-US,en;q=0.9"
    spec = SourceSpec(
        slug="amazon_com",
        name="Amazon.com",
        kind=SourceKind.RETAILER,
        base_url="https://www.amazon.com",
        country="US",
        default_tier=FetchTier.HTTP,
        rate_limit_rps=0.1,
        schedule_minutes=360,
        cache_ttl_seconds=3600,
        notes="Same DOM shapes as amazon.de; only .de was probed live, .com relies on the shared logic.",
        config={"currency": "USD"},
    )
