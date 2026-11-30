"""SQLAlchemy models.

Portability notes:
* JSON columns use JSONB on Postgres and TEXT-backed JSON on SQLite.
* Money is stored as float rounded to cents. Prices are compared and ordered in
  SQL, so a string/Decimal column is not an option; exact decimal arithmetic
  happens in `core.currency` before the value is written.
* Embeddings are raw float32 bytes. On Postgres this can be swapped for a
  pgvector column; at single-user scale a brute-force numpy scan over a few tens
  of thousands of rows is well under a millisecond, so the dependency is not
  worth forcing.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, ClassVar

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from pricewatch.core.enums import (
    Condition,
    FetchTier,
    ListingKind,
    ListingStatus,
    MatchStatus,
    NotificationStatus,
    RunStatus,
    WatchType,
)

JSONType = sa.JSON().with_variant(JSONB, "postgresql")


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict] = {dict[str, Any]: JSONType, list[Any]: JSONType}


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


# --------------------------------------------------------------------------
# Sources
# --------------------------------------------------------------------------
class Source(Base, TimestampMixin):
    """A scrapeable site. Rows are seeded from adapters but user-editable."""

    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(sa.String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(sa.String(128))
    kind: Mapped[str] = mapped_column(sa.String(32), index=True)
    base_url: Mapped[str] = mapped_column(sa.String(512))
    country: Mapped[str] = mapped_column(sa.String(8), default="")
    enabled: Mapped[bool] = mapped_column(default=True, index=True)

    default_tier: Mapped[str] = mapped_column(sa.String(32), default=FetchTier.HTTP.value)
    rate_limit_rps: Mapped[float] = mapped_column(default=0.2)
    cache_ttl_seconds: Mapped[int] = mapped_column(default=3600)
    schedule_minutes: Mapped[int] = mapped_column(default=60)
    config: Mapped[dict[str, Any]] = mapped_column(default=dict)

    # health
    last_run_at: Mapped[datetime | None] = mapped_column(default=None)
    last_status: Mapped[str | None] = mapped_column(sa.String(32), default=None)
    consecutive_blocks: Mapped[int] = mapped_column(default=0)
    cooldown_until: Mapped[datetime | None] = mapped_column(default=None)
    # Set when selectors failed and the LLM extraction fallback carried the run.
    needs_attention: Mapped[bool] = mapped_column(default=False)

    @property
    def in_cooldown(self) -> bool:
        if self.cooldown_until is None:
            return False
        until = self.cooldown_until
        if until.tzinfo is None:
            until = until.replace(tzinfo=UTC)
        return until > utcnow()

    offers: Mapped[list[Offer]] = relationship(back_populates="source")
    listings: Mapped[list[Listing]] = relationship(back_populates="source")
    runs: Mapped[list[ScrapeRun]] = relationship(back_populates="source")


# --------------------------------------------------------------------------
# Products & offers
# --------------------------------------------------------------------------
class Product(Base, TimestampMixin):
    """Canonical product: the thing a user tracks, backed by many offers."""

    __tablename__ = "products"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(sa.String(512), index=True)
    normalized_title: Mapped[str] = mapped_column(sa.String(512), index=True, default="")
    brand: Mapped[str | None] = mapped_column(sa.String(128), index=True, default=None)
    model: Mapped[str | None] = mapped_column(sa.String(128), index=True, default=None)
    category: Mapped[str | None] = mapped_column(sa.String(128), index=True, default=None)
    attrs: Mapped[dict[str, Any]] = mapped_column(default=dict)
    image_url: Mapped[str | None] = mapped_column(sa.String(1024), default=None)
    embedding: Mapped[bytes | None] = mapped_column(sa.LargeBinary, default=None)

    offers: Mapped[list[Offer]] = relationship(back_populates="product")

    __table_args__ = (sa.Index("ix_products_brand_model", "brand", "model"),)


class Offer(Base, TimestampMixin):
    """One product at one source."""

    __tablename__ = "offers"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(sa.ForeignKey("sources.id", ondelete="CASCADE"))
    product_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("products.id", ondelete="SET NULL"), default=None, index=True
    )
    external_id: Mapped[str] = mapped_column(sa.String(256), index=True)
    url: Mapped[str] = mapped_column(sa.String(1024))
    title: Mapped[str] = mapped_column(sa.String(512))
    normalized_title: Mapped[str] = mapped_column(sa.String(512), default="")
    image_url: Mapped[str | None] = mapped_column(sa.String(1024), default=None)
    seller: Mapped[str | None] = mapped_column(sa.String(256), default=None)
    condition: Mapped[str] = mapped_column(sa.String(32), default=Condition.NEW.value)

    current_price: Mapped[float | None] = mapped_column(default=None)
    currency: Mapped[str] = mapped_column(sa.String(8), default="EUR")
    current_price_eur: Mapped[float | None] = mapped_column(default=None, index=True)
    shipping_eur: Mapped[float | None] = mapped_column(default=None)
    in_stock: Mapped[bool] = mapped_column(default=True)

    first_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    last_price_change_at: Mapped[datetime | None] = mapped_column(default=None)
    is_active: Mapped[bool] = mapped_column(default=True, index=True)
    raw: Mapped[dict[str, Any]] = mapped_column(default=dict)
    embedding: Mapped[bytes | None] = mapped_column(sa.LargeBinary, default=None)

    source: Mapped[Source] = relationship(back_populates="offers")
    product: Mapped[Product | None] = relationship(back_populates="offers")
    price_points: Mapped[list[PricePoint]] = relationship(
        back_populates="offer", cascade="all, delete-orphan"
    )

    __table_args__ = (
        sa.UniqueConstraint("source_id", "external_id", name="uq_offer_source_external"),
    )

    @hybrid_property
    def landed_eur(self) -> float | None:
        """Price plus shipping: what the buyer actually pays."""
        if self.current_price_eur is None:
            return None
        return self.current_price_eur + (self.shipping_eur or 0)

    @landed_eur.inplace.expression
    @classmethod
    def _landed_eur_sql(cls) -> sa.ColumnElement[float]:
        return cls.current_price_eur + sa.func.coalesce(cls.shipping_eur, 0)


# --------------------------------------------------------------------------
# Listings (secondhand goods + real estate)
# --------------------------------------------------------------------------
class Listing(Base, TimestampMixin):
    """A classified ad. Unlike offers these are unique items, never merged into
    a canonical product - two identical phones from two sellers are two listings."""

    __tablename__ = "listings"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(sa.ForeignKey("sources.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(
        sa.String(32), index=True, default=ListingKind.SECONDHAND.value
    )
    external_id: Mapped[str] = mapped_column(sa.String(256), index=True)
    url: Mapped[str] = mapped_column(sa.String(1024))
    title: Mapped[str] = mapped_column(sa.String(512), index=True)
    normalized_title: Mapped[str] = mapped_column(sa.String(512), default="")
    description: Mapped[str | None] = mapped_column(sa.Text, default=None)
    seller: Mapped[str | None] = mapped_column(sa.String(256), default=None)
    condition: Mapped[str] = mapped_column(sa.String(32), default=Condition.UNKNOWN.value)

    price: Mapped[float | None] = mapped_column(default=None)
    currency: Mapped[str] = mapped_column(sa.String(8), default="EUR")
    price_eur: Mapped[float | None] = mapped_column(default=None, index=True)

    location: Mapped[str | None] = mapped_column(sa.String(256), index=True, default=None)
    city: Mapped[str | None] = mapped_column(sa.String(128), index=True, default=None)
    district: Mapped[str | None] = mapped_column(sa.String(128), index=True, default=None)
    lat: Mapped[float | None] = mapped_column(default=None)
    lon: Mapped[float | None] = mapped_column(default=None)

    # Real-estate specifics, promoted out of attrs because they are filtered on.
    property_type: Mapped[str | None] = mapped_column(sa.String(64), index=True, default=None)
    area_m2: Mapped[float | None] = mapped_column(default=None, index=True)
    rooms: Mapped[int | None] = mapped_column(default=None, index=True)
    floor: Mapped[int | None] = mapped_column(default=None)
    total_floors: Mapped[int | None] = mapped_column(default=None)
    year_built: Mapped[int | None] = mapped_column(default=None)
    price_per_m2_eur: Mapped[float | None] = mapped_column(default=None, index=True)

    images: Mapped[list[Any]] = mapped_column(default=list)
    attrs: Mapped[dict[str, Any]] = mapped_column(default=dict)
    raw: Mapped[dict[str, Any]] = mapped_column(default=dict)
    embedding: Mapped[bytes | None] = mapped_column(sa.LargeBinary, default=None)

    status: Mapped[str] = mapped_column(
        sa.String(32), default=ListingStatus.ACTIVE.value, index=True
    )
    posted_at: Mapped[datetime | None] = mapped_column(default=None)
    first_seen_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    last_price_change_at: Mapped[datetime | None] = mapped_column(default=None)

    # Set when this listing is judged a repost/duplicate of an earlier one, so
    # "new listing" alerts do not fire for sellers bumping their ad.
    duplicate_of_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("listings.id", ondelete="SET NULL"), default=None, index=True
    )

    source: Mapped[Source] = relationship(back_populates="listings")
    price_points: Mapped[list[PricePoint]] = relationship(
        back_populates="listing", cascade="all, delete-orphan"
    )

    __table_args__ = (
        sa.UniqueConstraint("source_id", "external_id", name="uq_listing_source_external"),
        sa.Index("ix_listings_re_filter", "kind", "city", "district", "price_eur"),
    )


# --------------------------------------------------------------------------
# Price history
# --------------------------------------------------------------------------
class PricePoint(Base):
    """Append-only price observation for exactly one offer or one listing.

    A row is written only when something changed or 24h elapsed since the last
    observation, which keeps the table small while still giving charts a spine.
    """

    __tablename__ = "price_points"

    id: Mapped[int] = mapped_column(primary_key=True)
    offer_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("offers.id", ondelete="CASCADE"), default=None
    )
    listing_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("listings.id", ondelete="CASCADE"), default=None
    )
    observed_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    price: Mapped[float | None] = mapped_column(default=None)
    currency: Mapped[str] = mapped_column(sa.String(8), default="EUR")
    price_eur: Mapped[float | None] = mapped_column(default=None)
    shipping_eur: Mapped[float | None] = mapped_column(default=None)
    area_m2: Mapped[float | None] = mapped_column(default=None)
    in_stock: Mapped[bool] = mapped_column(default=True)

    offer: Mapped[Offer | None] = relationship(back_populates="price_points")
    listing: Mapped[Listing | None] = relationship(back_populates="price_points")

    __table_args__ = (
        sa.CheckConstraint(
            "(offer_id IS NOT NULL AND listing_id IS NULL) "
            "OR (offer_id IS NULL AND listing_id IS NOT NULL)",
            name="ck_price_point_single_subject",
        ),
        sa.Index("ix_price_points_offer_time", "offer_id", "observed_at"),
        sa.Index("ix_price_points_listing_time", "listing_id", "observed_at"),
    )

    @hybrid_property
    def landed_eur(self) -> float | None:
        """Price plus shipping at the time."""
        if self.price_eur is None:
            return None
        return self.price_eur + (self.shipping_eur or 0)

    @landed_eur.inplace.expression
    @classmethod
    def _landed_eur_sql(cls) -> sa.ColumnElement[float]:
        return cls.price_eur + sa.func.coalesce(cls.shipping_eur, 0)


# --------------------------------------------------------------------------
# Watches & notifications
# --------------------------------------------------------------------------
class Watch(Base, TimestampMixin):
    __tablename__ = "watches"

    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(sa.String(32), index=True)
    name: Mapped[str] = mapped_column(sa.String(256))
    enabled: Mapped[bool] = mapped_column(default=True, index=True)

    # product watches
    product_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("products.id", ondelete="CASCADE"), default=None
    )
    target_price_eur: Mapped[float | None] = mapped_column(default=None)
    notify_on: Mapped[str] = mapped_column(sa.String(32), default="any_drop")
    drop_threshold_pct: Mapped[float] = mapped_column(default=5.0)

    # search / real-estate watches
    query: Mapped[str | None] = mapped_column(sa.String(512), default=None)
    source_ids: Mapped[list[Any]] = mapped_column(default=list)  # empty = all enabled
    criteria: Mapped[dict[str, Any]] = mapped_column(default=dict)

    notify_instant: Mapped[bool] = mapped_column(default=True)
    include_in_digest: Mapped[bool] = mapped_column(default=True)
    muted_until: Mapped[datetime | None] = mapped_column(default=None)
    last_checked_at: Mapped[datetime | None] = mapped_column(default=None)
    last_triggered_at: Mapped[datetime | None] = mapped_column(default=None)
    check_interval_minutes: Mapped[int] = mapped_column(default=60)

    product: Mapped[Product | None] = relationship()
    notifications: Mapped[list[Notification]] = relationship(
        back_populates="watch", cascade="all, delete-orphan"
    )

    @property
    def is_muted(self) -> bool:
        if self.muted_until is None:
            return False
        until = self.muted_until
        if until.tzinfo is None:
            until = until.replace(tzinfo=UTC)
        return until > utcnow()


class Notification(Base):
    """Outbox. `dedup_key` is what prevents duplicate alerts across restarts."""

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    watch_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("watches.id", ondelete="CASCADE"), default=None
    )
    channel: Mapped[str] = mapped_column(sa.String(32), default="telegram")
    event: Mapped[str] = mapped_column(sa.String(64))  # new_listing | price_drop | restock | digest
    dedup_key: Mapped[str] = mapped_column(sa.String(256), unique=True, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(
        sa.String(32), default=NotificationStatus.PENDING.value, index=True
    )
    attempts: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(sa.Text, default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    sent_at: Mapped[datetime | None] = mapped_column(default=None)

    watch: Mapped[Watch | None] = relationship(back_populates="notifications")


class Setting(Base):
    """Singleton-ish key/value store for runtime-editable configuration."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(sa.String(128), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(default=dict)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


# --------------------------------------------------------------------------
# Ops
# --------------------------------------------------------------------------
class ScrapeRun(Base):
    __tablename__ = "scrape_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(
        sa.ForeignKey("sources.id", ondelete="CASCADE"), index=True
    )
    trigger: Mapped[str] = mapped_column(
        sa.String(32), default="schedule"
    )  # schedule|manual|search
    started_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(default=None)
    status: Mapped[str] = mapped_column(sa.String(32), default=RunStatus.RUNNING.value, index=True)
    tier_used: Mapped[str | None] = mapped_column(sa.String(32), default=None)
    items_found: Mapped[int] = mapped_column(default=0)
    items_new: Mapped[int] = mapped_column(default=0)
    items_changed: Mapped[int] = mapped_column(default=0)
    requests_made: Mapped[int] = mapped_column(default=0)
    used_llm_fallback: Mapped[bool] = mapped_column(default=False)
    errors: Mapped[list[Any]] = mapped_column(default=list)
    notes: Mapped[str | None] = mapped_column(sa.Text, default=None)

    source: Mapped[Source] = relationship(back_populates="runs")


class MatchCandidate(Base):
    """Medium-confidence offer->product merges awaiting human review."""

    __tablename__ = "match_candidates"

    id: Mapped[int] = mapped_column(primary_key=True)
    offer_id: Mapped[int] = mapped_column(
        sa.ForeignKey("offers.id", ondelete="CASCADE"), index=True
    )
    product_id: Mapped[int] = mapped_column(
        sa.ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    similarity: Mapped[float] = mapped_column(default=0.0)
    verdict: Mapped[str | None] = mapped_column(sa.String(32), default=None)
    reason: Mapped[str | None] = mapped_column(sa.Text, default=None)
    status: Mapped[str] = mapped_column(
        sa.String(32), default=MatchStatus.PENDING.value, index=True
    )
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    offer: Mapped[Offer] = relationship()
    product: Mapped[Product] = relationship()

    __table_args__ = (sa.UniqueConstraint("offer_id", "product_id", name="uq_match_offer_product"),)


# --------------------------------------------------------------------------
# Store-chain promotions and brochures
# --------------------------------------------------------------------------
class Promotion(Base):
    """One promoted product from a chain's weekly offers or brochure.

    Promotions are short-lived and dated, so they live apart from offers: no
    product matching, no price history, just "what is cheap this week".
    `chain` is the store (lidl, kaufland...) while `source_id` is the adapter
    that collected it, since one aggregator may cover several chains.
    """

    __tablename__ = "promotions"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(
        sa.ForeignKey("sources.id", ondelete="CASCADE"), index=True
    )
    chain: Mapped[str] = mapped_column(sa.String(48), index=True)
    external_id: Mapped[str] = mapped_column(sa.String(256))
    title: Mapped[str] = mapped_column(sa.String(512))
    normalized_title: Mapped[str] = mapped_column(sa.String(512), default="", index=True)
    brand: Mapped[str | None] = mapped_column(sa.String(128), default=None)
    description: Mapped[str | None] = mapped_column(sa.Text, default=None)
    url: Mapped[str | None] = mapped_column(sa.String(1024), default=None)
    image_url: Mapped[str | None] = mapped_column(sa.String(1024), default=None)

    price: Mapped[float | None] = mapped_column(default=None)
    currency: Mapped[str] = mapped_column(sa.String(8), default="EUR")
    price_eur: Mapped[float | None] = mapped_column(default=None, index=True)
    old_price_eur: Mapped[float | None] = mapped_column(default=None)
    discount_pct: Mapped[float | None] = mapped_column(default=None, index=True)
    unit: Mapped[str | None] = mapped_column(sa.String(64), default=None)

    category: Mapped[str] = mapped_column(sa.String(32), index=True, default="other")
    raw_category: Mapped[str | None] = mapped_column(sa.String(256), default=None)
    # Loyalty-programme name when the price needs a card/app (Lidl Plus...).
    loyalty: Mapped[str | None] = mapped_column(sa.String(64), default=None)
    valid_from: Mapped[date | None] = mapped_column(sa.Date, default=None, index=True)
    valid_to: Mapped[date | None] = mapped_column(sa.Date, default=None, index=True)

    is_active: Mapped[bool] = mapped_column(default=True, index=True)
    first_seen_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    raw: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # Set when the row was read out of a brochure PDF rather than a web page.
    # Such rows are retired with their brochure, not by the chain's web run.
    brochure_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("brochures.id", ondelete="SET NULL"), default=None, index=True
    )

    __table_args__ = (
        sa.UniqueConstraint("source_id", "external_id", name="uq_promotion_source_external"),
        sa.Index("ix_promotions_browse", "is_active", "category", "chain"),
    )


class Brochure(Base):
    """A chain's leaflet/catalogue (viewer link or PDF) for a date range."""

    __tablename__ = "brochures"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(
        sa.ForeignKey("sources.id", ondelete="CASCADE"), index=True
    )
    chain: Mapped[str] = mapped_column(sa.String(48), index=True)
    external_id: Mapped[str] = mapped_column(sa.String(256))
    title: Mapped[str] = mapped_column(sa.String(512))
    url: Mapped[str] = mapped_column(sa.String(1024))
    pdf_url: Mapped[str | None] = mapped_column(sa.String(1024), default=None)
    cover_url: Mapped[str | None] = mapped_column(sa.String(1024), default=None)
    page_count: Mapped[int | None] = mapped_column(default=None)
    valid_from: Mapped[date | None] = mapped_column(sa.Date, default=None, index=True)
    valid_to: Mapped[date | None] = mapped_column(sa.Date, default=None, index=True)
    is_active: Mapped[bool] = mapped_column(default=True, index=True)
    first_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    # Product extraction from the PDF (promos.brochure_extract): when it last
    # succeeded, how many tries so far, and how many products it found.
    items_extracted_at: Mapped[datetime | None] = mapped_column(default=None)
    extract_attempts: Mapped[int] = mapped_column(default=0)
    items_found: Mapped[int | None] = mapped_column(default=None)

    __table_args__ = (
        sa.UniqueConstraint("source_id", "external_id", name="uq_brochure_source_external"),
    )


class PromotionAlert(Base):
    """Which promotions a promotion watch has already reported, so scheduled
    messages carry only offers the user has not been told about."""

    __tablename__ = "promotion_alerts"

    id: Mapped[int] = mapped_column(primary_key=True)
    watch_id: Mapped[int] = mapped_column(
        sa.ForeignKey("watches.id", ondelete="CASCADE"), index=True
    )
    promotion_key: Mapped[str] = mapped_column(sa.String(300))
    valid_to: Mapped[date | None] = mapped_column(sa.Date, default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (sa.UniqueConstraint("watch_id", "promotion_key", name="uq_promotion_alert"),)


class PromoPriceHistory(Base):
    """What a chain has charged for a product in its promotions over time.

    One row per spell at one price: a new row starts when the price (or the
    "was" price) changes, otherwise `last_seen` moves forward. Kept far longer
    than promotions themselves, so a "−40%" can be checked against what the
    chain asked in earlier weeks. `product_key` is the normalized title, with
    " #card" appended for loyalty-card prices.
    """

    __tablename__ = "promo_price_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    chain: Mapped[str] = mapped_column(sa.String(48))
    product_key: Mapped[str] = mapped_column(sa.String(520))
    price_eur: Mapped[float] = mapped_column()
    old_price_eur: Mapped[float | None] = mapped_column(default=None)
    first_seen: Mapped[date] = mapped_column(sa.Date)
    last_seen: Mapped[date] = mapped_column(sa.Date, index=True)

    __table_args__ = (sa.Index("ix_promo_history_product", "chain", "product_key", "last_seen"),)


__all__ = [
    "Base",
    "Brochure",
    "Listing",
    "ListingKind",
    "MatchCandidate",
    "Notification",
    "Offer",
    "PricePoint",
    "Product",
    "PromoPriceHistory",
    "Promotion",
    "PromotionAlert",
    "ScrapeRun",
    "Setting",
    "ShoppingList",
    "ShoppingListItem",
    "Source",
    "Watch",
    "WatchType",
    "utcnow",
]


class PushSubscription(Base):
    __tablename__ = "push_subscriptions"
    id: Mapped[int] = mapped_column(primary_key=True)
    endpoint: Mapped[str] = mapped_column(sa.String(2048), unique=True)
    keys: Mapped[dict[str, Any]] = mapped_column(default=dict)
    after_notification_id: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class PushDelivery(Base):
    __tablename__ = "push_deliveries"
    id: Mapped[int] = mapped_column(primary_key=True)
    subscription_id: Mapped[int] = mapped_column(
        sa.ForeignKey("push_subscriptions.id", ondelete="CASCADE"), index=True
    )
    notification_id: Mapped[int] = mapped_column(
        sa.ForeignKey("notifications.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(sa.String(32), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(sa.Text, default=None)
    next_attempt_at: Mapped[datetime] = mapped_column(default=utcnow)
    __table_args__ = (
        sa.UniqueConstraint("subscription_id", "notification_id", name="uq_push_delivery"),
    )


# --------------------------------------------------------------------------
# Shopping lists
# --------------------------------------------------------------------------
class ShoppingList(Base, TimestampMixin):
    """A named list the user fills from promotions, offers, products or by hand."""

    __tablename__ = "shopping_lists"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(120))
    position: Mapped[int] = mapped_column(default=0)

    items: Mapped[list[ShoppingListItem]] = relationship(
        back_populates="shopping_list",
        cascade="all, delete-orphan",
        order_by="ShoppingListItem.position",
    )


class ShoppingListItem(Base, TimestampMixin):
    """One line of a shopping list.

    `kind` + `ref_id` point at what it was added from (promotion, offer,
    product, listing) or are `custom`/NULL for a typed-in line. Title, store,
    price and validity are a snapshot taken when added, so the line survives
    the promotion being retired at the end of its week.
    """

    __tablename__ = "shopping_list_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    list_id: Mapped[int] = mapped_column(
        sa.ForeignKey("shopping_lists.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(sa.String(16), default="custom")
    ref_id: Mapped[int | None] = mapped_column(default=None)
    title: Mapped[str] = mapped_column(sa.String(512))
    store: Mapped[str | None] = mapped_column(sa.String(128), default=None)
    chain: Mapped[str | None] = mapped_column(sa.String(48), default=None)
    url: Mapped[str | None] = mapped_column(sa.String(1024), default=None)
    image_url: Mapped[str | None] = mapped_column(sa.String(1024), default=None)
    price_eur: Mapped[float | None] = mapped_column(default=None)
    old_price_eur: Mapped[float | None] = mapped_column(default=None)
    unit: Mapped[str | None] = mapped_column(sa.String(64), default=None)
    valid_to: Mapped[date | None] = mapped_column(sa.Date, default=None)
    quantity: Mapped[int] = mapped_column(default=1)
    checked: Mapped[bool] = mapped_column(default=False)
    note: Mapped[str | None] = mapped_column(sa.String(512), default=None)
    position: Mapped[int] = mapped_column(default=0)

    shopping_list: Mapped[ShoppingList] = relationship(back_populates="items")

    __table_args__ = (sa.Index("ix_shopping_list_items_ref", "kind", "ref_id"),)


class InstalledPack(Base, TimestampMixin):
    """Installed definitions and one previous revision for explicit rollback."""

    __tablename__ = "source_packs"

    id: Mapped[str] = mapped_column(sa.String(48), primary_key=True)
    document: Mapped[dict[str, Any]] = mapped_column(JSONType)
    previous: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
