"""Isolated Playwright fixture server. Never imported by the production application."""

# ruff: noqa: E402 -- configure the isolated database before importing the app
import os
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock

sandbox = tempfile.TemporaryDirectory(prefix="pricewatch-e2e-")
os.environ.update(
    PW_DATA_DIR=sandbox.name,
    PW_DATABASE_URL=f"sqlite+aiosqlite:///{sandbox.name}/e2e.db",
    PW_API_TOKEN="e2e-token",
    PW_RUN_SCHEDULER="0",
    PW_RUN_TELEGRAM="0",
    PW_LLM_ENABLED="false",
)
prefix = os.environ.get("PW_BASE_PATH", "")
os.environ["PW_FRONTEND_DIST"] = str(
    Path(__file__).resolve().parents[2] / "frontend" / ("dist-e2e-prefix" if prefix else "dist")
)

import sqlalchemy as sa
import uvicorn
from fastapi import Depends

from pricewatch.adapters.base import BaseAdapter, SourceSpec, register
from pricewatch.api.app import app
from pricewatch.api.deps import require_token
from pricewatch.core.db import session_scope
from pricewatch.core.enums import SourceKind
from pricewatch.core.models import Listing, Source
from pricewatch.core.schemas import RawItem
from pricewatch.notify import telegram
from pricewatch.scraping.pipeline import ingest_offer
from pricewatch.watches.engine import evaluate_events

item = RawItem(
    external_id="e2e-t14",
    title="ThinkPad T14",
    url="https://fixture.example/laptop",
    price=1000,
    shipping=0,
)


class FixtureAdapter(BaseAdapter):
    spec = SourceSpec(
        slug="e2e_fixture",
        name="Fixture shop",
        kind=SourceKind.RETAILER,
        base_url="https://fixture.example",
    )

    async def search(self, query, filters):
        yield item

    async def fetch_item(self, url):
        return item


original_lifespan = app.router.lifespan_context


@asynccontextmanager
async def lifespan(application):
    async with original_lifespan(application):
        register(FixtureAdapter())
        async with session_scope() as session:
            await session.execute(sa.update(Source).values(enabled=False))
            source = Source(
                slug="e2e_fixture",
                name="Fixture shop",
                kind="retailer",
                base_url="https://fixture.example",
            )
            session.add(source)
            await session.flush()
            await ingest_offer(session, source, item)
            homes = Source(
                slug="e2e_homes",
                name="Fixture homes",
                kind="real_estate",
                base_url="https://homes.example",
                enabled=False,
            )
            session.add(homes)
            await session.flush()
            # Varna listings spread over named neighbourhoods for the property map.
            for n, (title, district, ptype, price) in enumerate(
                [
                    ("Двустаен апартамент", "кв. Виница", "apartment", 95_000),
                    ("Тристаен апартамент", "Виница", "apartment", 140_000),
                    ("Едностаен апартамент", "Виница", "apartment", 70_000),
                    ("Къща с двор", "м-т Боровец - юг", "house", 210_000),
                    ("Парцел", "Галата", "plot", 45_000),
                    ("Мезонет", "Бриз", "maisonette", 260_000),
                ]
            ):
                session.add(
                    Listing(
                        source_id=homes.id,
                        external_id=f"varna-{n}",
                        url=f"https://homes.example/{n}",
                        title=title,
                        kind="real_estate",
                        city="Варна",
                        district=district,
                        property_type=ptype,
                        price_eur=price,
                        area_m2=80,
                    )
                )
        from pricewatch.packs.adapter import PackAdapter
        from pricewatch.packs.service import refresh_runtime

        async def fixture_read(self, url):
            if not url.startswith("https://de-fixture.example/"):
                raise ValueError("Only fixture URLs are available in the E2E server")
            return '<h1>International desk</h1><article><h2>International desk</h2><a href="/products/desk">View</a><span class="price">1.299,95 €</span></article>'

        PackAdapter.read = fixture_read
        async with session_scope() as session:
            await refresh_runtime(session)
        telegram.send_message = AsyncMock(return_value=True)
        yield
    sandbox.cleanup()


app.router.lifespan_context = lifespan


@app.post(f"{prefix}/_test/price-drop", dependencies=[Depends(require_token)])
async def price_drop():
    async with session_scope() as session:
        source = await session.scalar(sa.select(Source).where(Source.slug == "e2e_fixture"))
        changes = await ingest_offer(session, source, item.model_copy(update={"price": 800}))
        await evaluate_events(session, changes.events)
    return {"changed": True}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("E2E_PORT", "4174")))
