"""Pydantic contracts: the adapter output type and the API DTOs."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from pricewatch.core.enums import Condition, FetchTier, ListingKind, NotifyOn, WatchType

NonNegative = Annotated[float, Field(ge=0)]


# --------------------------------------------------------------------------
# Adapter output
# --------------------------------------------------------------------------
class RawItem(BaseModel):
    """What every adapter yields. The ingest pipeline owns everything after this:
    normalisation, currency conversion, upsert, history, matching, alerts."""

    external_id: str
    url: str
    title: str
    price: float | None = None
    currency: str = "EUR"
    image_url: str | None = None
    images: list[str] = Field(default_factory=list)
    description: str | None = None
    seller: str | None = None
    condition: Condition = Condition.UNKNOWN
    in_stock: bool = True
    shipping: float | None = None
    posted_at: datetime | None = None

    # Classifieds / real estate
    location: str | None = None
    city: str | None = None
    district: str | None = None
    lat: float | None = None
    lon: float | None = None
    property_type: str | None = None
    area_m2: float | None = None
    rooms: int | None = None
    floor: int | None = None
    total_floors: int | None = None
    year_built: int | None = None

    brand: str | None = None
    model: str | None = None
    category: str | None = None
    attrs: dict[str, Any] = Field(default_factory=dict)
    raw: dict[str, Any] = Field(default_factory=dict)

    @field_validator("title")
    @classmethod
    def _clean_title(cls, v: str) -> str:
        cleaned = " ".join(v.split())
        if not cleaned:
            raise ValueError("title must not be empty")
        return cleaned[:512]

    @field_validator("price", "shipping")
    @classmethod
    def _sane_price(cls, v: float | None) -> float | None:
        if v is None:
            return None
        if v < 0 or v > 1e9:
            return None
        return round(v, 2)


class Filters(BaseModel):
    """Search/crawl constraints passed to adapters and used by watch matching."""

    min_price_eur: NonNegative | None = None
    max_price_eur: NonNegative | None = None
    condition: Condition | None = None
    category: str | None = None
    kind: ListingKind | None = None
    region: str | None = None
    city: str | None = None
    # A big city has a few hundred neighbourhood spellings ("кв. Виница", "Виница", ...).
    districts: list[str] = Field(default_factory=list, max_length=500)
    property_type: str | None = None
    # Several types at once; property_type stays for older watches and callers.
    property_types: list[str] = Field(default_factory=list, max_length=20)
    min_area_m2: NonNegative | None = None
    max_area_m2: NonNegative | None = None
    min_rooms: int | None = Field(default=None, ge=0, le=100)
    max_rooms: int | None = Field(default=None, ge=0, le=100)
    max_price_per_m2_eur: NonNegative | None = None
    has_water: bool = False
    has_electricity: bool = False
    max_pages: int = Field(default=2, ge=1, le=10)
    limit: int = Field(default=60, ge=1, le=200)

    @model_validator(mode="after")
    def ordered_ranges(self):
        if self.region:
            from pricewatch.core.property_locations import REGIONS

            if self.region not in REGIONS:
                raise ValueError("Unknown Bulgarian region")
        for low, high in (
            (self.min_price_eur, self.max_price_eur),
            (self.min_area_m2, self.max_area_m2),
            (self.min_rooms, self.max_rooms),
        ):
            if low is not None and high is not None and low > high:
                raise ValueError("minimum filter values cannot exceed maximum values")
        return self

    def wanted_property_types(self) -> list[str]:
        types = [t for t in self.property_types if t]
        if self.property_type and self.property_type not in types:
            types.insert(0, self.property_type)
        return types

    def per_property_type(self) -> list[Filters]:
        """One Filters per wanted type: portals search a single type at a time."""
        types = self.wanted_property_types()
        if not self.property_types:
            return [self]
        return [self.model_copy(update={"property_type": t, "property_types": []}) for t in types]


# --------------------------------------------------------------------------
# API DTOs
# --------------------------------------------------------------------------
class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class SourceOut(ORMModel):
    id: int
    slug: str
    name: str
    kind: str
    base_url: str
    country: str
    enabled: bool
    default_tier: str
    rate_limit_rps: float
    schedule_minutes: int
    last_run_at: datetime | None
    last_status: str | None
    consecutive_blocks: int
    cooldown_until: datetime | None
    needs_attention: bool
    config: dict[str, Any] = Field(default_factory=dict)


class SourceUpdate(BaseModel):
    enabled: bool | None = None
    rate_limit_rps: float | None = Field(default=None, gt=0, le=10)
    schedule_minutes: int | None = Field(default=None, ge=10, le=10080)
    default_tier: FetchTier | None = None
    config: dict[str, Any] | None = None
    needs_attention: bool | None = None


class OfferOut(ORMModel):
    id: int
    source_id: int
    product_id: int | None
    url: str
    title: str
    image_url: str | None
    seller: str | None
    condition: str
    current_price: float | None
    currency: str
    current_price_eur: float | None
    shipping_eur: float | None
    in_stock: bool
    is_active: bool
    first_seen_at: datetime
    last_seen_at: datetime


class ProductOut(ORMModel):
    id: int
    title: str
    brand: str | None
    model: str | None
    category: str | None
    image_url: str | None
    attrs: dict[str, Any]


class ProductDetail(ProductOut):
    offers: list[OfferOut] = Field(default_factory=list)
    best_price_eur: float | None = None
    lowest_ever_eur: float | None = None
    highest_ever_eur: float | None = None


class ListingOut(ORMModel):
    id: int
    source_id: int
    kind: str
    url: str
    title: str
    description: str | None
    price: float | None
    currency: str
    price_eur: float | None
    location: str | None
    city: str | None
    district: str | None
    lat: float | None
    lon: float | None
    property_type: str | None
    area_m2: float | None
    rooms: int | None
    floor: int | None
    total_floors: int | None
    year_built: int | None
    price_per_m2_eur: float | None
    images: list[Any]
    attrs: dict[str, Any]
    condition: str
    seller: str | None
    status: str
    posted_at: datetime | None
    first_seen_at: datetime
    last_seen_at: datetime
    duplicate_of_id: int | None


class SearchResult(BaseModel):
    """Unified shape the UI renders, whether it came from an offer or a listing."""

    kind: str  # "offer" | "listing"
    id: int | None = None
    source_slug: str
    source_name: str
    title: str
    url: str
    price: float | None
    currency: str
    price_eur: float | None
    image_url: str | None = None
    condition: str = Condition.UNKNOWN.value
    location: str | None = None
    seller: str | None = None
    product_id: int | None = None
    posted_at: datetime | None = None
    has_history: bool = False
    relevance_score: float = 0.0
    last_seen_at: datetime | None = None
    shipping_eur: float | None = None
    source_attention: bool = False


class WatchCreate(BaseModel):
    type: WatchType
    name: str | None = Field(default=None, min_length=1, max_length=256)
    product_id: int | None = None
    target_price_eur: NonNegative | None = None
    notify_on: NotifyOn = NotifyOn.ANY_DROP
    drop_threshold_pct: float = Field(default=5.0, ge=0, le=100)
    query: str | None = Field(default=None, min_length=1, max_length=512)
    source_ids: list[int] = Field(default_factory=list)
    criteria: dict[str, Any] = Field(default_factory=dict)
    notify_instant: bool = True
    include_in_digest: bool = True
    check_interval_minutes: int = Field(default=60, ge=10, le=10080)
    # Alert on matches already stored when the watch is created.
    send_existing: bool = True


class WatchUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=256)
    enabled: bool | None = None
    target_price_eur: NonNegative | None = None
    notify_on: NotifyOn | None = None
    drop_threshold_pct: float | None = Field(default=None, ge=0, le=100)
    query: str | None = Field(default=None, min_length=1, max_length=512)
    source_ids: list[int] | None = None
    criteria: dict[str, Any] | None = None
    notify_instant: bool | None = None
    include_in_digest: bool | None = None
    check_interval_minutes: int | None = Field(default=None, ge=10, le=10080)
    muted_until: datetime | None = None


class WatchOut(ORMModel):
    id: int
    type: str
    name: str
    enabled: bool
    product_id: int | None
    target_price_eur: float | None
    notify_on: str
    drop_threshold_pct: float
    query: str | None
    source_ids: list[Any]
    criteria: dict[str, Any]
    notify_instant: bool
    include_in_digest: bool
    muted_until: datetime | None
    last_checked_at: datetime | None
    last_triggered_at: datetime | None
    check_interval_minutes: int
    created_at: datetime


class NotificationOut(ORMModel):
    id: int
    watch_id: int | None
    event: str
    status: str
    payload: dict[str, Any]
    created_at: datetime
    sent_at: datetime | None
    attempts: int
    error: str | None
    channel: str
    push_deliveries: list[dict[str, Any]] = Field(default_factory=list)


class ScrapeRunOut(ORMModel):
    id: int
    source_id: int
    trigger: str
    started_at: datetime
    finished_at: datetime | None
    status: str
    tier_used: str | None
    items_found: int
    items_new: int
    items_changed: int
    requests_made: int
    used_llm_fallback: bool
    errors: list[Any]
    notes: str | None


class MatchCandidateOut(ORMModel):
    id: int
    offer_id: int
    product_id: int
    similarity: float
    verdict: str | None
    reason: str | None
    status: str
    created_at: datetime
