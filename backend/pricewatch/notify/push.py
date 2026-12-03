"""Optional Web Push with an outbox independent of Telegram delivery state."""

import asyncio
import base64
import importlib.util
import json
import os
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlparse

import sqlalchemy as sa

from pricewatch.config import settings
from pricewatch.core.currency import format_money
from pricewatch.core.models import Notification, PushDelivery, PushSubscription, Watch, utcnow
from pricewatch.notify.telegram import in_quiet_hours, sync_display_currency


def installed() -> bool:
    return importlib.util.find_spec("pywebpush") is not None


def configured() -> bool:
    subject = settings.web_push_subject
    return (
        settings.web_push_enabled
        and installed()
        and (subject.startswith("mailto:") or subject.startswith("https://"))
    )


def private_key_path() -> Path:
    return settings.data_dir / "webpush-private.pem"


def public_key() -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    path = private_key_path()
    if not path.exists():
        key = ec.generate_private_key(ec.SECP256R1())
        encoded = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(encoded)
        except FileExistsError:
            pass
    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    encoded = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return base64.urlsafe_b64encode(encoded).decode().rstrip("=")


def _send(subscription: PushSubscription, notification: Notification) -> None:
    from pywebpush import webpush

    payload = notification.payload or {}
    base = os.environ.get("PW_BASE_PATH", "").rstrip("/")
    data = json.dumps(
        {
            "title": str(payload.get("title") or payload.get("watch_name") or "PriceWatch alert")[
                :120
            ],
            "body": notification.event.replace("_", " ")
            + (
                f" · {format_money(payload['price_eur'])}"
                if payload.get("price_eur") is not None
                else ""
            ),
            "url": f"{base}/notifications",
            "tag": f"pricewatch-{notification.id}",
        }
    )
    webpush(
        subscription_info={"endpoint": subscription.endpoint, "keys": subscription.keys},
        data=data,
        vapid_private_key=str(private_key_path()),
        vapid_claims={"sub": settings.web_push_subject},
        ttl=3600,
        timeout=10,
    )


async def flush_push(session, limit: int = 25) -> int:
    if not configured() or in_quiet_hours():
        return 0
    await sync_display_currency(session)
    subscriptions = list((await session.scalars(sa.select(PushSubscription))).all())
    for subscription in subscriptions:
        notifications = list(
            (
                await session.scalars(
                    sa.select(Notification)
                    .where(Notification.id > subscription.after_notification_id)
                    .order_by(Notification.id)
                    .limit(100)
                )
            ).all()
        )
        for notification in notifications:
            watch = (
                await session.get(Watch, notification.watch_id) if notification.watch_id else None
            )
            if watch and watch.enabled and watch.notify_instant and not watch.is_muted:
                session.add(
                    PushDelivery(subscription_id=subscription.id, notification_id=notification.id)
                )
            subscription.after_notification_id = notification.id
    await session.flush()
    pending = list(
        (
            await session.scalars(
                sa.select(PushDelivery)
                .where(
                    PushDelivery.status == "pending",
                    PushDelivery.attempts < 5,
                    PushDelivery.next_attempt_at <= utcnow(),
                )
                .order_by(PushDelivery.id)
                .limit(limit)
            )
        ).all()
    )
    sent = 0
    expired = set()
    for delivery in pending:
        if delivery.subscription_id in expired:
            continue
        subscription = await session.get(PushSubscription, delivery.subscription_id)
        notification = await session.get(Notification, delivery.notification_id)
        if subscription is None or notification is None:
            continue
        watch = await session.get(Watch, notification.watch_id) if notification.watch_id else None
        if watch is None or not watch.enabled or not watch.notify_instant or watch.is_muted:
            delivery.status = "suppressed"
            continue
        delivery.attempts += 1
        try:
            await asyncio.to_thread(_send, subscription, notification)
            delivery.status = "sent"
            delivery.error = None
            sent += 1
        except Exception as exc:  # noqa: BLE001 - record each delivery independently
            status = getattr(exc, "status_code", None)
            if status is None and getattr(exc, "response", None) is not None:
                status = exc.response.status_code
            # Avoid storing subscription endpoints, credentials, or server response bodies.
            delivery.error = f"Push service HTTP {status}" if status else "Push service unavailable"
            if status in (404, 410):
                expired.add(subscription.id)
                await session.execute(
                    sa.delete(PushDelivery).where(PushDelivery.subscription_id == subscription.id)
                )
                await session.delete(subscription)
            elif delivery.attempts >= 5:
                delivery.status = "failed"
            else:
                delivery.next_attempt_at = utcnow() + timedelta(minutes=2**delivery.attempts)
    await session.flush()
    return sent


def validate_endpoint(endpoint: str) -> str:
    parsed = urlparse(endpoint)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Push endpoint must be an HTTPS URL")
    return endpoint
