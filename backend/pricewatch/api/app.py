"""FastAPI application."""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger

from pricewatch.api.routers import (
    analytics,
    catalog,
    lists,
    promotions,
    push,
    search,
    sources,
    system,
    transfer,
    watches,
)
from pricewatch.config import settings
from pricewatch.core.db import dispose_engine, init_db, session_scope

# The API can also host the scheduler, so a single `pricewatch serve` runs the
# whole system. Set PW_RUN_SCHEDULER=0 to split them into separate processes.
RUN_SCHEDULER = os.environ.get("PW_RUN_SCHEDULER", "1") not in ("0", "false", "no")
RUN_TELEGRAM = os.environ.get("PW_RUN_TELEGRAM", "1") not in ("0", "false", "no")
# Derived from this file's location by default, which breaks when the package is imported
# from an installed copy rather than the source tree — the built SPA then appears missing
# and only the API is served. PW_FRONTEND_DIST states it outright.
FRONTEND_DIST = (
    Path(os.environ["PW_FRONTEND_DIST"])
    if os.environ.get("PW_FRONTEND_DIST")
    else Path(__file__).resolve().parents[3] / "frontend" / "dist"
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not settings.api_token or settings.api_token == "change-me":
        raise RuntimeError(
            "PW_API_TOKEN is not configured. Run `pricewatch init` or set a strong token."
        )
    await init_db()
    from pricewatch.core.db import secure_storage_permissions

    secure_storage_permissions()
    from pricewatch.adapters.base import load_adapters
    from pricewatch.tasks.runner import (
        normalize_offer_conditions,
        recover_stale_runs,
        sync_sources,
    )

    load_adapters()
    async with session_scope() as session:
        from pricewatch.notify.telegram import get_setting

        for key in (
            "llm_provider",
            "lm_studio_url",
            "llm_model",
            "embed_model",
            "llm_enabled",
            "digest_hour",
            "digest_minute",
            "quiet_hours_start",
            "quiet_hours_end",
            "default_drop_threshold_pct",
            "deal_alerts_enabled",
            "deal_alerts_scope",
            "deal_min_discount_pct",
            "public_url",
        ):
            setattr(settings, key, await get_setting(session, key, getattr(settings, key)))
        created = await sync_sources(session)
        normalized_offers = await normalize_offer_conditions(session)
    if created:
        logger.info("Registered {} new sources", created)
    if normalized_offers:
        logger.info("Normalized {} storefront offer conditions", normalized_offers)
    recovered = await recover_stale_runs()
    if recovered:
        logger.warning("Recovered {} interrupted scrape runs", recovered)

    if RUN_SCHEDULER:
        from pricewatch.tasks import scheduler as sched

        try:
            await sched.start()
        except Exception:
            logger.exception("Scheduler failed to start; API will run without it")

    telegram_stop = asyncio.Event()
    telegram_task = None
    if RUN_TELEGRAM:
        from pricewatch.bot.service import run_service

        telegram_task = asyncio.create_task(run_service(telegram_stop))

    yield

    if telegram_task is not None:
        telegram_stop.set()
        await telegram_task

    if RUN_SCHEDULER:
        from pricewatch.tasks import scheduler as sched

        await sched.shutdown()
    await dispose_engine()


app = FastAPI(
    title="PriceWatch",
    version="0.1.0",
    description="Self-hosted product and real-estate price tracker",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    # SAMEORIGIN rather than DENY: the Tin AI Hub relays this app on its own origin, so
    # the only thing that can frame it is the site it is being served by. Anything else
    # is still refused, by this header and by frame-ancestors below.
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()"
    )
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; connect-src 'self'; img-src 'self' data: https:; "
        "style-src 'self' 'unsafe-inline'; script-src 'self'; object-src 'none'; "
        "base-uri 'self'; frame-ancestors 'self'",
    )
    return response

# When the app is served under a path by a reverse proxy — the Tin AI Hub relays it at
# /modules/pricewatch/app — every route it serves and every asset it emits has to carry
# that prefix. Unset, this is empty and the app serves from the origin root as before.
BASE_PATH = os.environ.get("PW_BASE_PATH", "").rstrip("/")
API_PREFIX = f"{BASE_PATH}/api/v1"
for router in (
    search.router,
    catalog.router,
    watches.router,
    sources.router,
    analytics.router,
    promotions.router,
    lists.router,
    system.router,
    transfer.router,
    push.router,
):
    app.include_router(router, prefix=API_PREFIX)


@app.get(f"{API_PREFIX}/readyz", tags=["system"])
async def readyz():
    import sqlalchemy as sa

    from pricewatch.core.db import get_engine
    from pricewatch.tasks.scheduler import scheduler

    database_ok = False
    try:
        async with asyncio.timeout(3), get_engine().connect() as connection:
            await connection.execute(sa.text("SELECT 1"))
            database_ok = True
    except Exception:
        logger.warning("Readiness database probe failed")
    scheduler_ok = not RUN_SCHEDULER or scheduler.running
    ready = database_ok and scheduler_ok
    return JSONResponse({"status": "ready" if ready else "unavailable",
                         "database": database_ok, "scheduler": scheduler_ok},
                        status_code=200 if ready else 503)


# Product pictures cropped out of brochure PDFs (promos.brochure_extract). Served
# without the API token, like the SPA assets: <img> cannot send a bearer header,
# and the crops are public leaflet content.
from pricewatch.promos.brochure_extract import IMAGES_DIR, IMAGES_ROUTE  # noqa: E402

app.mount(
    f"{BASE_PATH}{IMAGES_ROUTE}",
    StaticFiles(directory=IMAGES_DIR, check_dir=False),
    name="brochure-images",
)

# Serve the built SPA when it exists, so one process serves the whole app.
if FRONTEND_DIST.exists():
    app.mount(
        f"{BASE_PATH}/assets",
        StaticFiles(directory=FRONTEND_DIST / "assets"),
        name="assets",
    )

    @app.get(f"{BASE_PATH}/{{full_path:path}}", include_in_schema=False)
    async def spa(full_path: str):
        root = FRONTEND_DIST.resolve()
        candidate = (root / full_path).resolve()
        if full_path and candidate.is_relative_to(root) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(FRONTEND_DIST / "index.html")
