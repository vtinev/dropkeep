"""Portable watch configuration. Imports are additive, idempotent, and send no alerts."""

import hashlib
import uuid
from datetime import datetime
from typing import Any, Literal

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from pricewatch.api.deps import Auth, Session
from pricewatch.api.routers.system import EDITABLE, _validated_setting
from pricewatch.api.routers.watches import _promo_criteria, _reschedule, _validate_criteria
from pricewatch.config import settings
from pricewatch.core.models import Offer, Product, Source, Watch
from pricewatch.core.schemas import WatchCreate
from pricewatch.core.text import normalize
from pricewatch.notify.telegram import get_setting, set_setting

router = APIRouter(prefix="/transfer", tags=["transfer"], dependencies=[Auth])
PORTABLE_SETTINGS = {
    "digest_hour",
    "digest_minute",
    "quiet_hours_start",
    "quiet_hours_end",
    "default_drop_threshold_pct",
    "llm_enabled",
    "llm_provider",
    "llm_model",
    "embed_model",
    "deal_alerts_enabled",
    "deal_alerts_scope",
    "deal_min_discount_pct",
}


class PortableOffer(BaseModel):
    source_slug: str
    external_id: str = Field(max_length=256)
    url: str = Field(pattern=r"^https?://", max_length=1024)
    title: str = Field(max_length=512)


class PortableProduct(BaseModel):
    identity: str | None = Field(default=None, max_length=128)
    title: str = Field(min_length=1, max_length=512)
    brand: str | None = None
    model: str | None = None
    category: str | None = None
    offers: list[PortableOffer] = Field(default_factory=list, max_length=100)


class PortableWatch(BaseModel):
    watch: WatchCreate
    enabled: bool = True
    source_slugs: list[str] = Field(default_factory=list, max_length=100)
    product: PortableProduct | None = None


class Configuration(BaseModel):
    version: Literal[1]
    watches: list[PortableWatch] = Field(default_factory=list, max_length=1000)
    settings: dict[str, Any] = Field(default_factory=dict)
    browser: dict[str, Any] = Field(default_factory=dict)


@router.get("/export")
async def export_configuration(session: Session) -> dict[str, Any]:
    sources = {s.id: s.slug for s in (await session.scalars(sa.select(Source))).all()}
    installation = await get_setting(session, "transfer_installation_id", None)
    if not installation:
        installation = uuid.uuid4().hex
        await set_setting(session, "transfer_installation_id", installation)
        await session.commit()
    watches = []
    for watch in (await session.scalars(sa.select(Watch).order_by(Watch.id))).all():
        fields = {key: getattr(watch, key) for key in WatchCreate.model_fields if key != "send_existing"}
        fields["product_id"] = None
        fields["source_ids"] = []
        product = None
        if watch.product_id:
            row = await session.get(Product, watch.product_id)
            if row:
                offers = (
                    await session.scalars(sa.select(Offer).where(Offer.product_id == row.id))
                ).all()
                product = {
                    "identity": f"{installation}:{row.id}",
                    "title": row.title,
                    "brand": row.brand,
                    "model": row.model,
                    "category": row.category,
                    "offers": [
                        {
                            "source_slug": sources[o.source_id],
                            "external_id": o.external_id,
                            "url": o.url,
                            "title": o.title,
                        }
                        for o in offers
                    ],
                }
        watches.append(
            {
                "watch": fields,
                "enabled": watch.enabled,
                "source_slugs": [sources[s] for s in watch.source_ids if s in sources],
                "product": product,
            }
        )
    preferences = {
        key: await get_setting(session, key, EDITABLE[key]()) for key in sorted(PORTABLE_SETTINGS)
    }
    return {"version": 1, "watches": watches, "settings": preferences}


@router.post("/import")
async def import_configuration(session: Session, payload: Configuration) -> dict[str, int]:
    unknown = set(payload.settings) - PORTABLE_SETTINGS
    if unknown:
        raise HTTPException(422, f"Unsupported portable settings: {sorted(unknown)}")
    preferences = {key: _validated_setting(key, value) for key, value in payload.settings.items()}
    sources = {s.slug: s for s in (await session.scalars(sa.select(Source))).all()}
    # Validate the whole document before writing anything.
    for entry in payload.watches:
        if entry.product and entry.watch.type != "product":
            raise HTTPException(422, "Only product watches may include a portable product")
        required = (
            set(entry.source_slugs) | {o.source_slug for o in entry.product.offers}
            if entry.product
            else set(entry.source_slugs)
        )
        if missing := required - sources.keys():
            raise HTTPException(
                422, f"Unknown sources: {sorted(missing)}. Register these sources before importing."
            )
        if entry.watch.type == "product" and not entry.product:
            raise HTTPException(422, "Product watches require a portable product")
        if entry.watch.type == "search" and not entry.watch.query:
            raise HTTPException(422, "Search watches require a query")
        if entry.watch.type == "promotion":
            entry.watch.criteria = _promo_criteria(entry.watch.criteria).model_dump()
        elif entry.watch.type != "product":
            _validate_criteria(entry.watch.criteria)
    created = skipped = 0
    for entry in payload.watches:
        fields = entry.watch.model_dump(mode="json", exclude={"send_existing"})
        fields["source_ids"] = sorted({sources[slug].id for slug in entry.source_slugs})
        fields["product_id"] = None
        fields["enabled"] = entry.enabled
        fields["name"] = (
            fields["name"]
            or (entry.product.title if entry.product else fields["query"])
            or "Imported watch"
        )
        if entry.product:
            product_data = entry.product
            matches = []
            for item in product_data.offers:
                match = await session.scalar(
                    sa.select(Offer).where(
                        Offer.source_id == sources[item.source_slug].id,
                        Offer.external_id == item.external_id,
                    )
                )
                if match:
                    matches.append(match)
            ids = {offer.product_id for offer in matches if offer.product_id}
            if len(ids) > 1:
                raise HTTPException(
                    409,
                    "Imported product spans multiple existing products; review its offers first",
                )
            product = await session.get(Product, next(iter(ids))) if ids else None
            identity = (
                product_data.identity
                or hashlib.sha256(product_data.model_dump_json().encode()).hexdigest()
            )
            if product is None:
                candidates = (
                    await session.scalars(
                        sa.select(Product).where(
                            Product.normalized_title == normalize(product_data.title)
                        )
                    )
                ).all()
                product = next(
                    (
                        candidate
                        for candidate in candidates
                        if identity in (candidate.attrs or {}).get("portable_identities", [])
                    ),
                    None,
                )
            if product is None:
                product = Product(
                    title=product_data.title,
                    normalized_title=normalize(product_data.title),
                    brand=product_data.brand,
                    model=product_data.model,
                    category=product_data.category,
                )
                session.add(product)
                await session.flush()
            product.attrs = {
                **(product.attrs or {}),
                "portable_identities": sorted(
                    set((product.attrs or {}).get("portable_identities", [])) | {identity}
                ),
            }
            for item in product_data.offers:
                existing = next(
                    (
                        o
                        for o in matches
                        if o.source_id == sources[item.source_slug].id
                        and o.external_id == item.external_id
                    ),
                    None,
                )
                if existing:
                    existing.product_id = product.id
                else:
                    session.add(
                        Offer(
                            source_id=sources[item.source_slug].id,
                            product_id=product.id,
                            external_id=item.external_id,
                            url=item.url,
                            title=item.title,
                            normalized_title=normalize(item.title),
                            in_stock=False,
                            last_seen_at=datetime(1970, 1, 1),
                        )
                    )
            fields["product_id"] = product.id
        existing_watches = (
            await session.scalars(
                sa.select(Watch).where(Watch.type == fields["type"], Watch.name == fields["name"])
            )
        ).all()
        if any(
            all(getattr(w, key) == value for key, value in fields.items()) for w in existing_watches
        ):
            skipped += 1
        else:
            session.add(Watch(**fields))
            await session.flush()
            created += 1
    for key, value in preferences.items():
        await set_setting(session, key, value)
    await session.commit()
    for key, value in preferences.items():
        setattr(settings, key, value)
    if set(preferences) & {"llm_enabled", "llm_provider", "llm_model", "embed_model"}:
        from pricewatch.llm.client import llm

        llm.reset()
    if set(preferences) & {"digest_hour", "digest_minute"}:
        from pricewatch.tasks.scheduler import reschedule_runtime_jobs, scheduler

        if scheduler.running:
            reschedule_runtime_jobs()
    await _reschedule()
    return {"created": created, "skipped": skipped}
