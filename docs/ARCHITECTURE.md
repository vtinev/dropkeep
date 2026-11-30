# Architecture

PriceWatch is a single-user service. `pricewatch serve` runs FastAPI, an
APScheduler instance, and the optional Telegram bot in one Python process.
The same service serves the React application built by Vite. Docker builds
the frontend and backend in separate stages and mounts a persistent data
directory for SQLite and backups.

## Data and collection

SQLAlchemy models in `backend/pricewatch/core/models.py` represent sources,
products, offers, listings, watches, and notifications. Alembic migrations
upgrade the database on startup. Source packs install explicit source
configurations through the source pack API. A fresh install starts with an
empty source list.

The fetcher in `backend/pricewatch/scraping/fetcher.py` selects the transport
required by each adapter. Adapters in `backend/pricewatch/adapters/` turn
site responses into structured records. The rate limiter and HTTP cache
limit repeated requests. Pack-defined adapters can describe public HTML
sources without adding Python code.

## API and jobs

The API is under `/api/v1` and uses bearer-token authentication for
application routes. The readiness endpoint is public. FastAPI's OpenAPI
schema describes search, catalog, watch, source, and settings operations.
A reverse-proxy deployment can configure a shared prefix for the API and
frontend assets.

The scheduler in `backend/pricewatch/tasks/scheduler.py` runs source crawls,
watch checks, notification delivery, and housekeeping. Watch rules evaluate
stored results and queue matching notifications. Telegram is optional, as
are the local LM Studio or Ollama integrations. Configure only the services
you intend to use.

See [Adding a source](ADDING_A_SOURCE.md) and [Source packs](SOURCE_PACKS.md)
for extension points.
