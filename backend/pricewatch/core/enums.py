"""Domain vocabularies.

These are plain string enums rather than DB-level enums: SQLite has no native
enum and altering a Postgres enum needs a migration, whereas a VARCHAR column
validated in the application layer stays portable and cheap to evolve.
"""

from __future__ import annotations

from enum import StrEnum


class SourceKind(StrEnum):
    RETAILER = "retailer"
    MARKETPLACE = "marketplace"  # secondhand / classifieds
    AGGREGATOR = "aggregator"  # price comparison sites
    REAL_ESTATE = "real_estate"
    CHAIN = "chain"  # store-chain promotions and brochures


class PromoCategory(StrEnum):
    """Quick-filter buckets for chain promotions (ordered as shown in the UI)."""

    GROCERIES = "groceries"
    DRINKS = "drinks"
    HOUSEHOLD = "household"  # cleaning, cosmetics, hygiene
    DIY = "diy"  # tools, building materials, "направи си сам"
    GARDEN = "garden"
    HOME = "home"  # furniture, decor, kitchenware, textiles
    ELECTRONICS = "electronics"  # appliances and gadgets
    CLOTHING = "clothing"
    KIDS = "kids"
    PETS = "pets"
    AUTO = "auto"
    OTHER = "other"


class ListingKind(StrEnum):
    SECONDHAND = "secondhand"
    REAL_ESTATE = "real_estate"


class Condition(StrEnum):
    NEW = "new"
    USED = "used"
    REFURBISHED = "refurbished"
    UNKNOWN = "unknown"


class ListingStatus(StrEnum):
    ACTIVE = "active"
    REMOVED = "removed"
    SOLD = "sold"


class WatchType(StrEnum):
    PRODUCT = "product"
    SEARCH = "search"
    REAL_ESTATE = "real_estate"
    PROMOTION = "promotion"  # chain offers matching keywords, sent on a schedule


class NotifyOn(StrEnum):
    ANY_DROP = "any_drop"
    BELOW_TARGET = "below_target"
    RESTOCK = "restock"


class NotificationStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"
    SUPPRESSED = "suppressed"  # held back by quiet hours, rolled into digest


class RunStatus(StrEnum):
    RUNNING = "running"
    OK = "ok"
    DEGRADED = "degraded"  # finished, but selectors failed / LLM fallback used
    BLOCKED = "blocked"
    ERROR = "error"


class MatchVerdict(StrEnum):
    SAME = "same"
    VARIANT = "variant"
    DIFFERENT = "different"


class MatchStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class FetchTier(StrEnum):
    """Cheapest capable fetch strategy wins; the fetcher escalates on blocks."""

    FEED = "feed"  # 0: sitemap / RSS / official JSON API
    HTTP = "http"  # 1: httpx or curl_cffi with TLS impersonation
    STEALTH_HTTP = "stealth_http"  # 2: Scrapling adaptive fetch
    BROWSER = "browser"  # 3: Obscura headless browser (stealth build)
    HARDENED_BROWSER = "hardened_browser"  # 4: Camoufox

    @property
    def level(self) -> int:
        return TIER_ORDER.index(self)


TIER_ORDER: list[FetchTier] = [
    FetchTier.FEED,
    FetchTier.HTTP,
    FetchTier.STEALTH_HTTP,
    FetchTier.BROWSER,
    FetchTier.HARDENED_BROWSER,
]


def next_tier(tier: FetchTier) -> FetchTier | None:
    """The next tier to try after `tier` was blocked, or None if exhausted."""
    idx = TIER_ORDER.index(tier)
    return TIER_ORDER[idx + 1] if idx + 1 < len(TIER_ORDER) else None
