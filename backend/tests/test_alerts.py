"""Alert delivery: message layout, grouping, quiet hours, deal relevance and
the watch preview used by the watch modal."""

from datetime import datetime, timedelta
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pricewatch.analytics.queries import best_deals
from pricewatch.api.routers import watches as watches_api
from pricewatch.config import settings
from pricewatch.core.models import Base, Notification, Offer, PricePoint, Source, Watch, utcnow
from pricewatch.core.schemas import WatchCreate
from pricewatch.notify import digest, telegram


@pytest.fixture
async def session(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'alerts.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        yield s
    await engine.dispose()


def _listing_payload(i: int, **extra) -> dict:
    return {
        "kind": "listing",
        "listing_id": i,
        "source_id": None,
        "title": f"Двустаен <апартамент> {i}",
        "url": f"https://imot.example/{i}",
        "price_eur": 85000 + i,
        "area_m2": 62,
        "rooms": 2,
        "price_per_m2_eur": 1371,
        "location": "Бриз, Варна",
        "watch_name": "Варна",
        "reason": {"type": "real_estate"},
        **extra,
    }


async def _watch(session, **fields) -> Watch:
    watch = Watch(
        type=fields.pop("type", "real_estate"), name=fields.pop("name", "Варна"), **fields
    )
    session.add(watch)
    await session.flush()
    return watch


async def test_single_alert_has_header_item_and_details(session):
    notification = Notification(event="new_listing", dedup_key="x", payload=_listing_payload(1))
    text, image = await telegram.format_notification(session, notification)
    lines = text.split("\n")
    assert lines[0] == "🏠 <b>New listing</b>  ·  <i>Варна</i>"
    assert lines[1] == ""
    assert lines[2] == '<b><a href="https://imot.example/1">Двустаен &lt;апартамент&gt; 1</a></b>'
    assert "<b>85 001 €</b>" in lines[3] and "1 371 €/m²" in lines[3]
    assert lines[4] == "📐 62 m²  ·  2 rooms"
    assert lines[5] == "📍 Бриз, Варна"
    assert image is None


async def test_price_drop_shows_old_new_saving_and_target(session):
    payload = {
        "title": "RTX 3090",
        "url": "https://shop/1",
        "price_eur": 790.0,
        "old_price_eur": 900.0,
        "drop_pct": 12.2,
        "reason": {"type": "product", "target_price_eur": 800},
        "watch_name": "GPU",
    }
    text, _ = await telegram.format_notification(
        session, Notification(event="price_drop", dedup_key="d", payload=payload)
    )
    assert text.startswith("📉 <b>Price drop −12%</b>  ·  <i>GPU</i>")
    assert "<s>900.00 €</s> → <b>790.00 €</b>  (−110.00 €)" in text
    assert "🎯 At or below your target of 800.00 €" in text


async def test_flush_groups_a_burst_from_one_watch_into_one_message(session, monkeypatch):
    burst = await _watch(session)
    single = await _watch(session, type="search", name="RTX 3090")
    muted = await _watch(session, name="Muted", muted_until=utcnow() + timedelta(hours=2))
    for i in range(5):
        session.add(
            Notification(
                watch_id=burst.id,
                event="new_listing",
                dedup_key=f"b{i}",
                payload=_listing_payload(i),
            )
        )
    session.add(
        Notification(
            watch_id=single.id,
            event="new_offer",
            dedup_key="s1",
            payload=_listing_payload(9, watch_name="RTX 3090"),
        )
    )
    session.add(
        Notification(
            watch_id=muted.id, event="new_listing", dedup_key="m1", payload=_listing_payload(7)
        )
    )
    await session.flush()

    sender = AsyncMock(return_value=True)
    monkeypatch.setattr(telegram, "send_message", sender)
    sent = await telegram.flush_outbox(session, respect_quiet=False)

    assert sent == 6
    assert sender.await_count == 2  # one grouped message + one single alert
    grouped = sender.await_args_list[0].args[1]
    assert grouped.startswith("🏠 <b>Варна</b>\n5 new listings\n\n1. ")
    assert grouped.count('<a href="https://imot.example/') == 5
    statuses = dict(
        (await session.execute(sa.select(Notification.dedup_key, Notification.status))).all()
    )
    assert statuses["m1"] == "suppressed"
    assert all(statuses[f"b{i}"] == "sent" for i in range(5)) and statuses["s1"] == "sent"


def test_group_message_caps_items_and_counts_the_rest():
    notes = [
        Notification(event="new_listing", dedup_key=str(i), payload=_listing_payload(i))
        for i in range(40)
    ]
    text = telegram.format_group("Варна", "real_estate", notes, {})
    assert len(text) <= telegram.MESSAGE_LIMIT
    assert "…and 25 more in PriceWatch" in text


def test_quiet_hours_use_the_configured_zone(monkeypatch):
    monkeypatch.setattr(settings, "timezone", "Europe/Sofia")
    sofia = ZoneInfo("Europe/Sofia")
    assert telegram.in_quiet_hours(datetime(2026, 10, 26, 23, 30, tzinfo=sofia), 22, 8)
    assert not telegram.in_quiet_hours(datetime(2026, 10, 26, 9, 0, tzinfo=sofia), 22, 8)
    assert telegram.local_now().utcoffset() == datetime.now(sofia).utcoffset()


async def _deal_offers(session):
    shop = Source(
        slug="shop", name="Shop BG", kind="retailer", base_url="https://shop.bg", config={}
    )
    session.add(shop)
    await session.flush()
    offers = []
    for i, title in enumerate(["Nvidia RTX 3090 24GB Palit", "Bosch drill GSR 12V"]):
        offer = Offer(
            source_id=shop.id,
            external_id=str(i),
            url=f"https://shop.bg/{i}",
            title=title,
            current_price_eur=70.0,
        )
        session.add(offer)
        await session.flush()
        for days in (30, 20, 10):
            session.add(
                PricePoint(
                    offer_id=offer.id, price_eur=100.0, observed_at=utcnow() - timedelta(days=days)
                )
            )
        offers.append(offer)
    await session.flush()
    return offers


async def test_deals_can_be_limited_to_what_the_user_watches(session):
    gpu, _drill = await _deal_offers(session)
    await _watch(session, type="search", name="GPU", query="RTX 3090")
    everything = await best_deals(session, hours=24 * 30, limit=10)
    mine = await best_deals(session, hours=24 * 30, limit=10, scope="interests")
    assert {d["title"] for d in everything} == {"Nvidia RTX 3090 24GB Palit", "Bosch drill GSR 12V"}
    assert [d["offer_id"] for d in mine] == [gpu.id]
    assert await best_deals(session, hours=24 * 30, limit=10, min_discount=40) == []


async def test_digest_leaves_deals_out_when_deal_alerts_are_off(session, monkeypatch):
    await _deal_offers(session)
    monkeypatch.setattr(settings, "deal_alerts_scope", "all")
    monkeypatch.setattr(settings, "deal_alerts_enabled", True)
    text, has_content = await digest.build_digest(session, hours=24 * 30)
    assert has_content and "🔥 <b>Best deals</b>" in text and "below its usual price" in text

    monkeypatch.setattr(settings, "deal_alerts_enabled", False)
    text, has_content = await digest.build_digest(session, hours=24 * 30)
    assert not has_content and "deals" not in text.lower()


async def test_watch_preview_counts_matches_without_saving(session):
    await _deal_offers(session)
    result = await watches_api.preview_watch(session, WatchCreate(type="search", query="RTX 3090"))
    assert result["total"] == 1 and result["items"][0]["title"] == "Nvidia RTX 3090 24GB Palit"
    empty = await watches_api.preview_watch(session, WatchCreate(type="search"))
    assert empty == {"total": 0, "more": False, "items": []}
    assert (await session.execute(sa.select(Watch))).first() is None


async def test_implausible_discounts_are_not_called_deals(session):
    offers = await _deal_offers(session)
    offers[1].current_price_eur = 10.0  # 90% below its own history: a data error
    await session.flush()
    titles = {d["title"] for d in await best_deals(session, hours=24 * 30, limit=10)}
    assert titles == {"Nvidia RTX 3090 24GB Palit"}
