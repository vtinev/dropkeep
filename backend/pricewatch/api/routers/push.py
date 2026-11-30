"""Browser push: server configuration, subscriptions, delivery retries and status."""

import base64

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from pricewatch.api.deps import Auth, Session
from pricewatch.core.models import Notification, PushDelivery, PushSubscription, utcnow
from pricewatch.notify import push

router = APIRouter(prefix="/push", tags=["push"], dependencies=[Auth])


class Subscription(BaseModel):
    endpoint: str = Field(max_length=2048)
    keys: dict[str, str]

    @field_validator("endpoint")
    @classmethod
    def endpoint_url(cls, value):
        return push.validate_endpoint(value)

    @field_validator("keys")
    @classmethod
    def valid_keys(cls, value):
        for key, length in [("auth", 16), ("p256dh", 65)]:
            encoded = value.get(key, "")
            try:
                raw = base64.b64decode(
                    encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True
                )
            except ValueError as exc:
                raise ValueError("Invalid push key") from exc
            if len(raw) != length or (key == "p256dh" and raw[0] != 4):
                raise ValueError("Invalid push key")
        return {key: value[key] for key in ("auth", "p256dh")}


class Endpoint(BaseModel):
    endpoint: str = Field(max_length=2048)


@router.get("/config")
async def config():
    ready = push.configured()
    return {
        "enabled": ready,
        "installed": push.installed(),
        "public_key": push.public_key() if ready else None,
        "reason": None
        if ready
        else "Install the Web Push add-on, set PW_WEB_PUSH_ENABLED=true and PW_WEB_PUSH_SUBJECT to a contact mailto: URL.",
    }


@router.post("/subscriptions", status_code=201)
async def subscribe(session: Session, payload: Subscription):
    if not push.configured():
        raise HTTPException(409, "Background push is not configured on this server")
    subscription = await session.scalar(
        sa.select(PushSubscription).where(PushSubscription.endpoint == payload.endpoint)
    )
    if subscription is None:
        subscription = PushSubscription(
            endpoint=payload.endpoint,
            keys=payload.keys,
            after_notification_id=await session.scalar(sa.select(sa.func.max(Notification.id)))
            or 0,
        )
        session.add(subscription)
    else:
        subscription.keys = payload.keys
    await session.commit()
    return {"subscribed": True}


@router.delete("/subscriptions", status_code=204)
async def unsubscribe(session: Session, payload: Endpoint):
    ids = sa.select(PushSubscription.id).where(PushSubscription.endpoint == payload.endpoint)
    await session.execute(sa.delete(PushDelivery).where(PushDelivery.subscription_id.in_(ids)))
    await session.execute(
        sa.delete(PushSubscription).where(PushSubscription.endpoint == payload.endpoint)
    )
    await session.commit()


@router.post("/deliveries/{delivery_id}/retry")
async def retry_delivery(session: Session, delivery_id: int):
    delivery = await session.get(PushDelivery, delivery_id)
    if delivery is None:
        raise HTTPException(404, "Push delivery not found")
    if delivery.status != "failed":
        raise HTTPException(409, "Only failed deliveries can be retried")
    delivery.status = "pending"
    delivery.attempts = 0
    delivery.error = None
    delivery.next_attempt_at = utcnow()
    await session.commit()
    return {"queued": True}


@router.post("/subscriptions/status")
async def subscription_status(session: Session, payload: Endpoint):
    row = await session.scalar(
        sa.select(PushSubscription.id).where(PushSubscription.endpoint == payload.endpoint)
    )
    return {"active": push.configured() and row is not None}
