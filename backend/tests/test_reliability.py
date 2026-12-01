"""Historical accuracy, WAL-safe backup, and the real API-to-outbox path."""

import sqlite3
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pricewatch.analytics.queries import real_estate_trend, score_listing_deal
from pricewatch.api.app import app
from pricewatch.config import settings
from pricewatch.core.db import get_session
from pricewatch.core.models import Base, Listing, Notification, Offer, PricePoint, Source
from pricewatch.core.schemas import RawItem
from pricewatch.scraping.pipeline import ingest_offer
from pricewatch.tasks.runner import backup_database
from pricewatch.watches.engine import evaluate_events


@pytest.fixture
async def database(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    sync = sa.create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(sync)
    sync.dispose()
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(settings, "llm_enabled", False)
    async with factory() as session:
        source = Source(slug="test", name="Test", kind="retailer", base_url="https://example.com")
        session.add(source)
        await session.commit()
        yield session, source, engine
    await engine.dispose()


async def test_trends_use_observations_once_per_listing_and_keep_old_area(database):
    session, source, _ = database
    listing = Listing(
        source_id=source.id,
        external_id="a",
        title="Flat",
        url="https://example.com/a",
        kind="real_estate",
        city="Sofia",
        area_m2=200,
        price_eur=500_000,
    )
    session.add(listing)
    await session.flush()
    for day, price, area in [(1, 100_000, 100), (2, 120_000, 100), (32, 160_000, 200)]:
        session.add(
            PricePoint(
                listing_id=listing.id,
                observed_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=day),
                price_eur=price,
                area_m2=area,
            )
        )
    await session.flush()
    result = await real_estate_trend(session, range_key="all")
    assert result["total"] == 1
    assert [
        (p["median_price"], p["median_price_per_m2"], p["count"]) for p in result["points"]
    ] == [(120_000, 1200, 1), (160_000, 800, 1)]
    listing.price_eur = 900_000
    listing.area_m2 = 300
    assert await real_estate_trend(session, range_key="all") == result


async def test_comparables_stay_in_city_and_property_type(database):
    session, source, _ = database

    def flat(key, city="Sofia", property_type="apartment", ppm=1000, status="active"):
        return Listing(
            source_id=source.id,
            external_id=key,
            title=key,
            url="https://example.com/" + key,
            kind="real_estate",
            city=city,
            district="Centre",
            property_type=property_type,
            rooms=2,
            price_eur=ppm * 100,
            price_per_m2_eur=ppm,
            status=status,
        )

    subject = flat("subject", ppm=700)
    session.add_all(
        [
            subject,
            *[flat(str(i)) for i in range(5)],
            flat("other-city", city="Varna", ppm=9000),
            flat("house", property_type="house", ppm=9000),
            flat("removed", status="removed", ppm=9000),
        ]
    )
    await session.flush()
    result = await score_listing_deal(session, subject)
    assert result["median"] == 1000
    assert result["sample"] == 5
    subject.city = None
    assert await score_listing_deal(session, subject) is None


async def test_backup_reads_committed_wal_and_can_be_restored(tmp_path, monkeypatch):
    from pricewatch.core import db

    path = tmp_path / "custom-name.db"
    source = sqlite3.connect(path)
    try:
        source.execute("PRAGMA journal_mode=WAL")
        source.execute("PRAGMA wal_autocheckpoint=0")
        source.execute("CREATE TABLE evidence (value TEXT)")
        source.execute("INSERT INTO evidence VALUES ('committed in WAL')")
        source.commit()
        monkeypatch.setattr(settings, "data_dir", tmp_path)
        monkeypatch.setattr(settings, "database_url", f"sqlite+aiosqlite:///{path}")
        monkeypatch.setattr(
            db, "get_engine", lambda: SimpleNamespace(url=sa.engine.make_url(settings.database_url))
        )
        backup = await backup_database()
        restored = sqlite3.connect(tmp_path / "restored.db")
        with sqlite3.connect(backup) as saved:
            saved.backup(restored)
        assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert restored.execute("SELECT value FROM evidence").fetchall() == [("committed in WAL",)]
        restored.close()
        assert not list((tmp_path / "backups").glob(".backup-*"))
    finally:
        source.close()


async def test_search_track_price_drop_deliver_once_through_real_api(database, monkeypatch):
    from pricewatch.adapters import base
    from pricewatch.notify import telegram

    session, source, _ = database
    item = RawItem(
        external_id="laptop",
        url="https://example.com/laptop",
        title="ThinkPad T14",
        price=1000,
        shipping=0,
    )
    await ingest_offer(session, source, item)
    await session.commit()
    adapter = SimpleNamespace(
        slug="test",
        listing_kind=None,
        fetch_config=lambda *args: nullcontext(),
        suggest_from_url=AsyncMock(return_value=item),
    )
    monkeypatch.setattr(base, "adapter_for_url", lambda url: adapter)
    sender = AsyncMock(return_value=True)
    monkeypatch.setattr(telegram, "send_message", sender)

    async def dependency():
        yield session

    app.dependency_overrides[get_session] = dependency
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {settings.api_token}"},
        ) as client:
            search = await client.get("/api/v1/search/stored", params={"q": "ThinkPad"})
            assert search.status_code == 200 and len(search.json()) == 1
            tracked = await client.post(
                "/api/v1/track-url", json={"url": item.url, "drop_threshold_pct": 5}
            )
            assert tracked.status_code == 200, tracked.text
            change = await ingest_offer(session, source, item.model_copy(update={"price": 800}))
            assert await evaluate_events(session, change.events) == 1
            assert await evaluate_events(session, change.events) == 0
            await session.commit()
            notifications = (await client.get("/api/v1/notifications")).json()
            assert len(notifications) == 1 and notifications[0]["payload"]["drop_pct"] == 20
            result = await client.post("/api/v1/notifications/flush")
            assert result.json() == {"sent": 1}
            assert (await client.post("/api/v1/notifications/flush")).json() == {"sent": 0}
            sender.assert_awaited_once()
            assert "800" in sender.call_args.args[1]
            stored = await session.get(Notification, notifications[0]["id"])
            assert stored.status == "sent"
            assert (await session.get(Offer, tracked.json()["offer_id"])).current_price_eur == 800
    finally:
        app.dependency_overrides.clear()


async def test_backup_rejects_invalid_copy_without_pruning_good_backups(tmp_path, monkeypatch):
    from pricewatch.core import db

    path = tmp_path / "invalid.db"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            "CREATE TABLE parent(id INTEGER PRIMARY KEY); CREATE TABLE child(parent_id INTEGER REFERENCES parent(id)); INSERT INTO child VALUES (99);"
        )
    directory = tmp_path / "backups"
    directory.mkdir()
    good = directory / "pricewatch-old.db"
    good.write_bytes(b"preserve me")
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "database_url", f"sqlite+aiosqlite:///{path}")
    monkeypatch.setattr(
        db, "get_engine", lambda: SimpleNamespace(url=sa.engine.make_url(settings.database_url))
    )
    with pytest.raises(RuntimeError, match="foreign key"):
        await backup_database(keep=1)
    assert list(directory.iterdir()) == [good]
    assert good.read_bytes() == b"preserve me"


async def test_portable_configuration_is_additive_idempotent_and_excludes_secrets(database):
    from pricewatch.api.routers.transfer import (
        Configuration,
        export_configuration,
        import_configuration,
    )
    from pricewatch.core.models import Product, Watch

    session, source, _ = database
    product = Product(title="ThinkPad T14", normalized_title="thinkpad t14")
    session.add(product)
    await session.flush()
    session.add_all(
        [
            Offer(
                source_id=source.id,
                product_id=product.id,
                external_id="t14",
                url="https://example.com/t14",
                title=product.title,
            ),
            Watch(type="product", name="Laptop", product_id=product.id, source_ids=[source.id]),
        ]
    )
    await session.commit()
    exported = await export_configuration(session)
    assert "telegram_bot_token" not in exported["settings"]
    assert exported["watches"][0]["source_slugs"] == ["test"]
    assert exported["watches"][0]["watch"]["product_id"] is None
    await session.execute(sa.delete(Watch))
    await session.execute(sa.delete(Offer))
    await session.execute(sa.delete(Product))
    await session.commit()
    assert await import_configuration(session, Configuration.model_validate(exported)) == {
        "created": 1,
        "skipped": 0,
    }
    assert await import_configuration(session, Configuration.model_validate(exported)) == {
        "created": 0,
        "skipped": 1,
    }
    offer = await session.scalar(sa.select(Offer))
    assert offer.current_price_eur is None and not offer.in_stock
    assert await session.scalar(sa.select(sa.func.count(Notification.id))) == 0


async def test_import_validates_entire_document_before_writing(database):
    from fastapi import HTTPException

    from pricewatch.api.routers.transfer import Configuration, import_configuration
    from pricewatch.core.models import Watch

    session, _, _ = database
    data = {
        "version": 1,
        "watches": [
            {"watch": {"type": "search", "name": "Good", "query": "laptop"}},
            {"watch": {"type": "search", "query": "phone"}, "source_slugs": ["missing"]},
        ],
    }
    with pytest.raises(HTTPException, match="Unknown sources"):
        await import_configuration(session, Configuration.model_validate(data))
    assert await session.scalar(sa.select(sa.func.count(Watch.id))) == 0


async def test_failed_alert_can_be_requeued_but_sent_alert_cannot(database):
    from fastapi import HTTPException

    from pricewatch.api.routers.watches import retry_notification

    session, _, _ = database
    alert = Notification(
        event="source_health", dedup_key="retry", status="failed", attempts=5, error="send failed"
    )
    session.add(alert)
    await session.commit()
    await retry_notification(session, alert.id)
    assert (alert.status, alert.attempts, alert.error) == ("pending", 0, None)
    alert.status = "sent"
    with pytest.raises(HTTPException, match="Only failed"):
        await retry_notification(session, alert.id)


async def test_push_delivery_is_independent_of_telegram_and_honors_mute(database, monkeypatch):
    from pricewatch.core.models import PushDelivery, PushSubscription, Watch
    from pricewatch.notify import push

    session, _, _ = database
    monkeypatch.setattr(push, "configured", lambda: True)
    monkeypatch.setattr(push, "in_quiet_hours", lambda: False)
    delivered = []
    monkeypatch.setattr(
        push, "_send", lambda subscription, notification: delivered.append(notification.id)
    )
    watch = Watch(type="search", name="Laptop", query="laptop")
    subscription = PushSubscription(endpoint="https://push.example.com/token", keys={})
    session.add_all([watch, subscription])
    await session.flush()
    alert = Notification(
        watch_id=watch.id, event="new_offer", dedup_key="push", status="failed", attempts=5
    )
    session.add(alert)
    await session.flush()
    assert await push.flush_push(session) == 1
    assert await push.flush_push(session) == 0
    assert delivered == [alert.id]
    watch.muted_until = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1)
    session.add(
        Notification(watch_id=watch.id, event="new_offer", dedup_key="muted", status="pending")
    )
    await session.flush()
    assert await push.flush_push(session) == 0
    assert await session.scalar(sa.select(sa.func.count(PushDelivery.id))) == 1


async def test_push_transient_failure_retries_and_expired_subscription_is_removed(
    database, monkeypatch
):
    from pricewatch.core.models import PushDelivery, PushSubscription, Watch
    from pricewatch.notify import push

    session, _, _ = database
    monkeypatch.setattr(push, "configured", lambda: True)
    monkeypatch.setattr(push, "in_quiet_hours", lambda: False)
    watch = Watch(type="search", name="Laptop", query="laptop")
    subscription = PushSubscription(endpoint="https://push.example.com/token", keys={})
    session.add_all([watch, subscription])
    await session.flush()
    session.add(Notification(watch_id=watch.id, event="new_offer", dedup_key="expired"))
    await session.flush()

    def transient(*args):
        raise RuntimeError("private endpoint must not appear in error")

    monkeypatch.setattr(push, "_send", transient)
    assert await push.flush_push(session) == 0
    delivery = await session.scalar(sa.select(PushDelivery))
    assert delivery.attempts == 1 and delivery.error == "Push service unavailable"
    assert delivery.status == "pending"

    class GoneError(Exception):
        status_code = 410

    def gone(*args):
        raise GoneError()

    monkeypatch.setattr(push, "_send", gone)
    delivery.next_attempt_at = datetime.now(UTC) - timedelta(minutes=1)
    assert await push.flush_push(session) == 0
    assert await session.scalar(sa.select(sa.func.count(PushSubscription.id))) == 0
    assert await session.scalar(sa.select(sa.func.count(PushDelivery.id))) == 0


async def test_csv_export_preserves_unknown_shipping_and_authentication(database):
    from pricewatch.core.models import Product

    session, source, _ = database
    source.name = "=formula"
    product = Product(title="Laptop")
    session.add(product)
    await session.flush()
    offer = Offer(
        source_id=source.id,
        product_id=product.id,
        external_id="csv",
        title="Laptop",
        url="https://example.com/csv",
    )
    session.add(offer)
    await session.flush()
    session.add(PricePoint(offer_id=offer.id, price_eur=100, shipping_eur=None))
    await session.commit()

    async def dependency():
        yield session

    app.dependency_overrides[get_session] = dependency
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            endpoint = f"/api/v1/products/{product.id}/history.csv"
            assert (await client.get(endpoint)).status_code == 401
            response = await client.get(
                endpoint, headers={"Authorization": f"Bearer {settings.api_token}"}
            )
            assert response.status_code == 200
            assert "'=formula" in response.text
            import csv
            import io

            row = next(iter(csv.DictReader(io.StringIO(response.text))))
            assert row["shipping_eur"] == ""
            assert float(row["price_eur"]) == 100
    finally:
        app.dependency_overrides.clear()


def test_upgrade_from_previous_schema_adds_area_and_push_without_inventing_history(tmp_path):
    from pricewatch.core.db import _migrate

    engine = sa.create_engine(f"sqlite:///{tmp_path / 'old-schema.db'}")
    with engine.begin() as connection:
        Base.metadata.create_all(connection)
        connection.exec_driver_sql("DROP TABLE push_deliveries")
        connection.exec_driver_sql("DROP TABLE push_subscriptions")
        connection.exec_driver_sql("ALTER TABLE price_points DROP COLUMN area_m2")
        connection.exec_driver_sql(
            "CREATE TABLE alembic_version(version_num VARCHAR(32) NOT NULL PRIMARY KEY)"
        )
        connection.exec_driver_sql(
            "INSERT INTO alembic_version VALUES ('0002_promo_price_history')"
        )
        _migrate(connection)
        assert "area_m2" in {c["name"] for c in sa.inspect(connection).get_columns("price_points")}
        assert {"push_subscriptions", "push_deliveries"} <= set(
            sa.inspect(connection).get_table_names()
        )
        assert "brochure_id" in {
            c["name"] for c in sa.inspect(connection).get_columns("promotions")
        }
        assert {"items_extracted_at", "extract_attempts", "items_found"} <= {
            c["name"] for c in sa.inspect(connection).get_columns("brochures")
        }
        assert (
            connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
            == "0008_drop_match_candidates"
        )
    engine.dispose()


async def test_readiness_detects_database_failure_and_missing_scheduler(database, monkeypatch):
    import importlib
    import json

    from pricewatch.core import db

    module = importlib.import_module("pricewatch.api.app")
    _, _, engine = database
    monkeypatch.setattr(db, "get_engine", lambda: engine)
    monkeypatch.setattr(module, "RUN_SCHEDULER", False)
    assert (await module.readyz()).status_code == 200
    monkeypatch.setattr(module, "RUN_SCHEDULER", True)
    missing = await module.readyz()
    assert missing.status_code == 503 and not json.loads(missing.body)["scheduler"]

    def unavailable():
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(db, "get_engine", unavailable)
    assert (await module.readyz()).status_code == 503
