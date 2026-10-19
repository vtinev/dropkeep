"""What a chain adapter yields. Everything else (EUR, discount, category,
expiry) is derived by `promos.service`, so adapters stay thin."""

from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel, Field


class PromoItem(BaseModel):
    chain: str  # slug from promos.chains.CHAINS, e.g. "lidl"
    external_id: str  # stable per chain item; include the campaign when the site reuses ids
    title: str
    url: str | None = None
    image_url: str | None = None
    price: float | None = None  # promotional price
    old_price: float | None = None  # regular price, when shown
    currency: str = "EUR"
    discount_pct: float | None = None  # only when the site states it and no old price exists
    unit: str | None = None  # "1 кг", "500 г", "бр."
    brand: str | None = None
    description: str | None = None
    raw_category: str | None = None  # the site's own category label
    category_hint: str | None = None  # a PromoCategory value if the adapter knows better
    loyalty: str | None = None  # "Lidl Plus", "Kaufland Card"... when the price needs it
    valid_from: date | None = None
    valid_to: date | None = None
    raw: dict[str, Any] = Field(default_factory=dict)


class BrochureItem(BaseModel):
    chain: str
    external_id: str
    title: str
    url: str  # human viewer page (or the PDF itself)
    pdf_url: str | None = None
    cover_url: str | None = None
    page_count: int | None = None
    valid_from: date | None = None
    valid_to: date | None = None
