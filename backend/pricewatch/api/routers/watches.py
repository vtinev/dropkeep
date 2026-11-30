"""Watch CRUD, dry-run testing and manual triggering."""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException
from pydantic import ValidationError

from pricewatch.api.deps import Auth, Paging, Session
from pricewatch.core.enums import WatchType
from pricewatch.core.models import Notification, Product, PushDelivery, Watch, utcnow
from pricewatch.core.schemas import Filters, NotificationOut, WatchCreate, WatchOut, WatchUpdate
from pricewatch.tasks.scheduler import sync_watch_jobs_if_running
from pricewatch.watches.engine import backfill_watch, dry_run

router = APIRouter(tags=["watches"], dependencies=[Auth])


def _validate_criteria(criteria: dict[str, Any]) -> None:
    try:
        Filters.model_validate(criteria)
    except ValidationError as exc:
        raise HTTPException(422, detail=exc.errors(include_context=False)) from exc


def _promo_criteria(criteria: dict[str, Any]):
    from pricewatch.promos.watch import PromoCriteria

    try:
        return PromoCriteria.model_validate(criteria)
    except ValidationError as exc:
        raise HTTPException(422, detail=exc.errors(include_context=False)) from exc


def promo_default_name(criteria) -> str:
    from pricewatch.promos.watch import default_name

    return default_name(criteria)


def _default_name(payload: WatchCreate, product: Product | None) -> str:
    if payload.name:
        return payload.name
    if product is not None:
        return product.title[:120]
    if payload.query:
        return payload.query[:120]
    criteria = payload.criteria or {}
    bits = [
        criteria.get("city") or criteria.get("region"),
        ", ".join(criteria.get("districts") or []) or None,
        ", ".join(criteria.get("property_types") or []) or criteria.get("property_type"),
        f"≤ €{criteria['max_price_eur']:,.0f}" if criteria.get("max_price_eur") else None,
    ]
    return " · ".join(str(b) for b in bits if b)[:120] or "Untitled watch"


@router.get("/watches", response_model=list[WatchOut])
async def list_watches(session: Session, type: str | None = None, enabled: bool | None = None):
    stmt = sa.select(Watch)
    if type:
        stmt = stmt.where(Watch.type == type)
    if enabled is not None:
        stmt = stmt.where(Watch.enabled.is_(enabled))
    return list((await session.execute(stmt.order_by(Watch.created_at.desc()))).scalars())


@router.post("/watches", response_model=WatchOut, status_code=201)
async def create_watch(session: Session, payload: WatchCreate):
    product = None
    if payload.type == WatchType.PRODUCT:
        if payload.product_id is None:
            raise HTTPException(400, "product_id is required for a product watch")
        product = await session.get(Product, payload.product_id)
        if product is None:
            raise HTTPException(404, "Product not found")
    elif payload.type == WatchType.SEARCH and not payload.query:
        raise HTTPException(400, "query is required for a search watch")
    promo = None
    if payload.type == WatchType.PROMOTION:
        promo = _promo_criteria(payload.criteria)
        payload.criteria = promo.model_dump()
        payload.name = payload.name or promo_default_name(promo)
        payload.include_in_digest = False  # it already is a scheduled summary
        payload.check_interval_minutes = max(60, payload.check_interval_minutes)
    elif payload.type != WatchType.PRODUCT:
        _validate_criteria(payload.criteria)

    watch = Watch(
        type=payload.type.value,
        name=_default_name(payload, product),
        product_id=payload.product_id,
        target_price_eur=payload.target_price_eur,
        notify_on=payload.notify_on,
        drop_threshold_pct=payload.drop_threshold_pct,
        query=payload.query,
        source_ids=payload.source_ids,
        criteria=payload.criteria,
        notify_instant=payload.notify_instant,
        include_in_digest=payload.include_in_digest,
        check_interval_minutes=payload.check_interval_minutes,
    )
    session.add(watch)
    await session.flush()

    # Alert on already-stored matches so a new watch is not silent until the
    # next crawl.
    if payload.send_existing and watch.type not in (
        WatchType.PRODUCT.value,
        WatchType.PROMOTION.value,
    ):
        await backfill_watch(session, watch)
    await session.commit()
    await sync_watch_jobs_if_running()
    return watch


PREVIEW_SCAN = 100


@router.post("/watches/preview")
async def preview_watch(session: Session, payload: WatchCreate) -> dict[str, Any]:
    """What an unsaved search, property or product watch would match among
    stored listings and offers right now. Saves and sends nothing."""
    if payload.type == WatchType.PROMOTION:
        raise HTTPException(400, "Use /promotion-watches/preview for promotion alerts")
    if payload.type == WatchType.SEARCH and not payload.query:
        return {"total": 0, "more": False, "items": []}
    if payload.type == WatchType.PRODUCT and payload.product_id is None:
        raise HTTPException(400, "product_id is required for a product watch")
    if payload.type != WatchType.PRODUCT:
        _validate_criteria(payload.criteria)
    draft = Watch(
        type=payload.type.value,
        name="preview",
        product_id=payload.product_id,
        query=payload.query,
        source_ids=payload.source_ids,
        criteria=payload.criteria,
        notify_on=payload.notify_on.value,
        drop_threshold_pct=payload.drop_threshold_pct,
        target_price_eur=payload.target_price_eur,
    )
    rows = await dry_run(session, draft, limit=PREVIEW_SCAN)
    return {"total": len(rows), "more": len(rows) >= PREVIEW_SCAN, "items": rows[:5]}


@router.get("/watches/{watch_id}", response_model=WatchOut)
async def get_watch(session: Session, watch_id: int):
    watch = await session.get(Watch, watch_id)
    if watch is None:
        raise HTTPException(404, "Watch not found")
    return watch


@router.patch("/watches/{watch_id}", response_model=WatchOut)
async def update_watch(session: Session, watch_id: int, payload: WatchUpdate):
    watch = await session.get(Watch, watch_id)
    if watch is None:
        raise HTTPException(404, "Watch not found")
    if payload.criteria is not None and watch.type == WatchType.PROMOTION.value:
        payload.criteria = _promo_criteria(payload.criteria).model_dump()
    elif payload.criteria is not None and watch.type != WatchType.PRODUCT.value:
        _validate_criteria(payload.criteria)
    if watch.type == WatchType.PROMOTION.value and payload.check_interval_minutes is not None:
        payload.check_interval_minutes = max(60, payload.check_interval_minutes)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(watch, field, value)
    await session.commit()
    await sync_watch_jobs_if_running()
    return watch


@router.delete("/watches/{watch_id}", status_code=204)
async def delete_watch(session: Session, watch_id: int):
    watch = await session.get(Watch, watch_id)
    if watch is None:
        raise HTTPException(404, "Watch not found")
    await session.delete(watch)
    await session.commit()
    await sync_watch_jobs_if_running()


@router.post("/watches/{watch_id}/mute")
async def mute_watch(session: Session, watch_id: int, hours: int = 24) -> dict[str, Any]:
    from datetime import timedelta

    watch = await session.get(Watch, watch_id)
    if watch is None:
        raise HTTPException(404, "Watch not found")
    watch.muted_until = utcnow() + timedelta(hours=hours) if hours > 0 else None
    await session.commit()
    return {"muted_until": watch.muted_until.isoformat() if watch.muted_until else None}


@router.post("/watches/{watch_id}/test")
async def test_watch(session: Session, watch_id: int, limit: int = 25):
    """What this watch would match right now. Sends nothing."""
    watch = await session.get(Watch, watch_id)
    if watch is None:
        raise HTTPException(404, "Watch not found")
    return await dry_run(session, watch, limit=limit)


@router.post("/watches/{watch_id}/run")
async def run_watch_now(session: Session, watch_id: int) -> dict[str, Any]:
    """Trigger this watch's crawl in the background."""
    watch = await session.get(Watch, watch_id)
    if watch is None:
        raise HTTPException(404, "Watch not found")
    if watch.type == WatchType.PROMOTION.value:
        # Wait for it: the user wants to see the Telegram message now.
        from pricewatch.promos.watch import run_promotion_watch

        result = await run_promotion_watch(watch_id, manual=True, refresh=False)
        return {"started": True, **result}
    from pricewatch.tasks.runner import run_watch, spawn_background

    spawn_background(run_watch(watch_id), name=f"watch-{watch_id}")
    return {"started": True, "watch_id": watch_id}


@router.post("/promotion-watches/preview")
async def preview_promotion_watch(session: Session, criteria: dict[str, Any]) -> dict[str, Any]:
    """How many current promotions a promotion watch would report, before saving."""
    from pricewatch.promos.watch import match

    total, rows = await match(session, _promo_criteria(criteria), limit=6)
    return {
        "total": total,
        "items": [
            {
                "id": p.id,
                "title": p.title,
                "chain": p.chain,
                "price_eur": p.price_eur,
                "discount_pct": p.discount_pct,
                "image_url": p.image_url,
            }
            for p in rows
        ],
    }


# --------------------------------------------------------------------------
# Notification log
# --------------------------------------------------------------------------
@router.get("/notifications", response_model=list[NotificationOut])
async def list_notifications(
    session: Session,
    paging: Paging,
    watch_id: int | None = None,
    status: str | None = None,
    browser: bool = False,
):
    stmt = sa.select(Notification)
    if browser:
        stmt = stmt.join(Watch, Watch.id == Notification.watch_id).where(
            Watch.enabled.is_(True),
            Watch.notify_instant.is_(True),
            sa.or_(Watch.muted_until.is_(None), Watch.muted_until <= utcnow()),
            Notification.status.in_(["pending", "sent"]),
        )
    if watch_id:
        stmt = stmt.where(Notification.watch_id == watch_id)
    if status:
        stmt = stmt.where(Notification.status == status)
    stmt = stmt.order_by(Notification.created_at.desc()).limit(paging.limit).offset(paging.offset)
    notifications = list((await session.execute(stmt)).scalars())
    deliveries = (
        list(
            (
                await session.scalars(
                    sa.select(PushDelivery)
                    .where(PushDelivery.notification_id.in_([n.id for n in notifications]))
                    .order_by(PushDelivery.id)
                )
            ).all()
        )
        if notifications
        else []
    )
    for notification in notifications:
        notification.push_deliveries = [
            {
                key: getattr(delivery, key)
                for key in ("id", "subscription_id", "status", "attempts", "error")
            }
            for delivery in deliveries
            if delivery.notification_id == notification.id
        ]
    return notifications


@router.post("/notifications/flush")
async def flush_now(session: Session) -> dict[str, Any]:
    """Send pending notifications immediately, ignoring quiet hours."""
    from pricewatch.notify.telegram import flush_outbox

    sent = await flush_outbox(session, respect_quiet=False)
    await session.commit()
    return {"sent": sent}


@router.post("/notifications/{notification_id}/retry", response_model=NotificationOut)
async def retry_notification(session: Session, notification_id: int):
    notification = await session.get(Notification, notification_id)
    if notification is None:
        raise HTTPException(404, "Notification not found")
    if notification.status != "failed":
        raise HTTPException(409, "Only failed notifications can be retried")
    notification.status = "pending"
    notification.attempts = 0
    notification.error = None
    await session.commit()
    return notification
