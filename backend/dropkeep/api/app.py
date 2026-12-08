"""FastAPI application."""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger

from dropkeep.api.routers import (
    analytics,
    catalog,
    lists,
    packs,
    promotions,
    push,
    regional,
    search,
    setup,
    sources,
    system,
    transfer,
    watches,
)
from dropkeep.config import settings
from dropkeep.core.db import dispose_engine, init_db, session_scope
from dropkeep.promos.brochure_extract import IMAGES_DIR, IMAGES_ROUTE

# The API can also host the scheduler, so a single `dropkeep serve` runs the
# whole system. Set PW_RUN_SCHEDULER=0 to split them into separate processes.
RUN_SCHEDULER = os.environ.get("PW_RUN_SCHEDULER", "1") not in ("0", "false", "no")
RUN_TELEGRAM = os.environ.get("PW_RUN_TELEGRAM", "1") not in ("0", "false", "no")
# Derived from this file's location by default, which breaks when the package is imported
# from an installed copy rather than the source tree - the built SPA then appears missing
# and only the API is served. PW_FRONTEND_DIST states it outright.
FRONTEND_DIST = (
    Path(os.environ["PW_FRONTEND_DIST"])
    if os.environ.get("PW_FRONTEND_DIST")
    else Path(__file__).resolve().parents[3] / "frontend" / "dist"
)


def first_start_message(code: str) -> str:
    """Return the connection instructions printed once on a new installation."""
    host = os.environ.get("PW_BIND") or settings.api_host
    if host in {"0.0.0.0", "::"}:  # noqa: S104 - shown as a local address, not bound
        host = "127.0.0.1"
    if ":" in host:
        host = f"[{host}]"
    port = os.environ.get("PW_HOST_PORT") or settings.api_port
    url = settings.public_url or f"http://{host}:{port}{BASE_PATH}"
    border = "=" * 60
    return "\n".join(
        [
            "",
            border,
            "Dropkeep is ready.",
            f"Open:          {url}",
            f"Pairing code:  {code}",
            "The code works once and expires in 10 minutes.",
            "New code:      docker compose exec dropkeep dropkeep pair",
            border,
        ]
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    from dropkeep.core.bootstrap import ensure_credentials

    pairing_code = ensure_credentials()
    await init_db()
    from dropkeep.core.db import secure_storage_permissions

    secure_storage_permissions()
    from dropkeep.adapters.base import load_adapters
    from dropkeep.tasks.runner import (
        normalize_offer_conditions,
        recover_stale_runs,
        sync_sources,
    )

    load_adapters()
    async with session_scope() as session:
        from dropkeep.notify.telegram import get_setting, sync_display_currency

        for key in (
            "locale",
            "timezone",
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
        await sync_display_currency(session)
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
        from dropkeep.tasks import scheduler as sched

        try:
            await sched.start()
        except Exception:  # noqa: BLE001 - serve requests if the scheduler fails
            logger.exception("Scheduler failed to start; API will run without it")

    telegram_stop = asyncio.Event()
    telegram_task = None
    if RUN_TELEGRAM:
        from dropkeep.bot.service import run_service

        telegram_task = asyncio.create_task(run_service(telegram_stop))

    if pairing_code:
        logger.info(first_start_message(pairing_code))
    yield

    if telegram_task is not None:
        telegram_stop.set()
        await telegram_task

    if RUN_SCHEDULER:
        from dropkeep.tasks import scheduler as sched

        await sched.shutdown()
    await dispose_engine()


app = FastAPI(
    title="Dropkeep",
    version=version("dropkeep"),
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
    # Allow embedding by a reverse proxy on the same origin.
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


# Prefix routes and assets when a reverse proxy serves the app under a path.
BASE_PATH = os.environ.get("PW_BASE_PATH", "").rstrip("/")
API_PREFIX = f"{BASE_PATH}/api/v1"
for router in (
    search.router,
    setup.router,
    catalog.router,
    watches.router,
    sources.router,
    packs.router,
    analytics.router,
    promotions.router,
    regional.router,
    lists.router,
    system.router,
    transfer.router,
    push.router,
):
    app.include_router(router, prefix=API_PREFIX)


@app.get(f"{API_PREFIX}/readyz", tags=["system"])
async def readyz():
    import sqlalchemy as sa

    from dropkeep.core.db import get_engine
    from dropkeep.tasks.scheduler import scheduler

    database_ok = False
    try:
        async with asyncio.timeout(3), get_engine().connect() as connection:
            await connection.execute(sa.text("SELECT 1"))
            database_ok = True
    except Exception:  # noqa: BLE001 - any probe failure means not ready
        logger.warning("Readiness database probe failed")
    scheduler_ok = not RUN_SCHEDULER or scheduler.running
    ready = database_ok and scheduler_ok
    return JSONResponse(
        {
            "status": "ready" if ready else "unavailable",
            "database": database_ok,
            "scheduler": scheduler_ok,
        },
        status_code=200 if ready else 503,
    )


# Product pictures cropped out of brochure PDFs (promos.brochure_extract). Served
# without the API token, like the SPA assets: <img> cannot send a bearer header,
# and the crops are public leaflet content.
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
        # These names (logo, icons, manifest, sw.js, index.html) stay the same between
        # releases, so caches must ask again each time; otherwise a CDN such as Cloudflare
        # and the browser keep serving the old file for hours. Hashed /assets/ are unaffected.
        revalidate = {"Cache-Control": "no-cache"}
        if full_path and candidate.is_relative_to(root) and candidate.is_file():
            return FileResponse(candidate, headers=revalidate)
        if full_path == "api" or full_path.startswith("api/"):
            # An unknown API path is an error, not a page of the web app.
            raise HTTPException(404, "Not found")
        return FileResponse(FRONTEND_DIST / "index.html", headers=revalidate)
