"""Pins tracking a listing URL and the track-URL error responses."""

import pytest
import sqlalchemy as sa
from fastapi import HTTPException

import pricewatch.adapters.base as base
import pricewatch.tasks.runner as runner
from pricewatch.adapters.base import BaseAdapter, SourceSpec
from pricewatch.api.routers.catalog import TrackUrlRequest, track_url
from pricewatch.core.enums import ListingKind, SourceKind
from pricewatch.core.models import Source, Watch
from pricewatch.core.schemas import RawItem
from tests.test_reliability import database  # noqa: F401 - shared fixture

URL = "https://homes.example/listing/7"
ITEM = RawItem(external_id="7", title="Two-room flat", url=URL, price=120_000)


class FakeEstate(BaseAdapter):
    spec = SourceSpec(
        slug="fake_estate",
        name="Homes",
        kind=SourceKind.REAL_ESTATE,
        base_url="https://homes.example",
    )
    listing_kind = ListingKind.REAL_ESTATE

    def __init__(self, item):
        super().__init__()
        self.item = item

    async def suggest_from_url(self, url):
        return self.item


@pytest.fixture
async def estate(database, monkeypatch):  # noqa: F811
    session, _, _ = database
    session.add(
        Source(
            slug="fake_estate", name="Homes", kind="real_estate", base_url="https://homes.example"
        )
    )
    await session.commit()
    adapter = FakeEstate(ITEM)
    monkeypatch.setattr(base, "adapter_for_url", lambda url: adapter)

    async def no_sync(session):
        return 0

    monkeypatch.setattr(runner, "sync_sources", no_sync)
    return session, adapter


async def test_tracking_a_listing_creates_then_updates_one_search_watch(estate):
    session, _ = estate
    first = await track_url(session, TrackUrlRequest(url=URL))
    assert (first["kind"], first["created"], first["title"], first["price_eur"]) == (
        "listing",
        True,
        "Two-room flat",
        120_000.0,
    )
    assert first["listing_id"] is not None
    second = await track_url(
        session, TrackUrlRequest(url=URL, name="Flat", check_interval_minutes=60)
    )
    assert (second["created"], second["watch_id"]) == (False, first["watch_id"])
    watch = await session.get(Watch, first["watch_id"])
    assert (watch.type, watch.name, watch.query, watch.check_interval_minutes) == (
        "search",
        "Flat",
        "Two-room flat",
        60,
    )
    assert await session.scalar(sa.select(sa.func.count(Watch.id))) == 1


async def test_unknown_address_is_refused(database, monkeypatch):  # noqa: F811
    session, _, _ = database
    monkeypatch.setattr(base, "adapter_for_url", lambda url: None)
    with pytest.raises(HTTPException) as caught:
        await track_url(session, TrackUrlRequest(url=URL))
    assert caught.value.status_code == 400


async def test_page_without_a_product_is_reported(estate):
    session, adapter = estate
    adapter.item = None
    with pytest.raises(HTTPException) as caught:
        await track_url(session, TrackUrlRequest(url=URL))
    assert (caught.value.status_code, caught.value.detail) == (
        422,
        "The page was fetched but no product or listing could be extracted",
    )


async def test_unreadable_page_is_a_bad_gateway(estate, monkeypatch):
    session, adapter = estate

    async def fail(url):
        raise OSError("connection reset")

    monkeypatch.setattr(adapter, "suggest_from_url", fail)
    with pytest.raises(HTTPException) as caught:
        await track_url(session, TrackUrlRequest(url=URL))
    assert (caught.value.status_code, caught.value.detail) == (
        502,
        "Could not read this page: connection reset",
    )
