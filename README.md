# PriceWatch

PriceWatch is a self-hosted product, second-hand, and Bulgarian real-estate tracker. It combines federated search, scheduled price history, product matching, browser/Telegram alerts, and optional local-LLM enrichment in one FastAPI + React application.

## Quick start

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), and Node.js 22+.

```bash
cd backend
uv sync --group dev
uv run pricewatch init
cd ../frontend
npm ci
npm run build
cd ../backend
uv run pricewatch serve
```

Open `http://127.0.0.1:8000`, then paste the generated API token on the Settings page. Runtime data and SQLite backups live in `data/` and are intentionally ignored by Git.

For browser scraping tiers, install `uv sync --extra browser`; for Scrapling, use `uv sync --extra stealth`. Obscura itself runs separately and is configured with `PW_OBSCURA_CDP_URL`.

## Docker

Generate a strong token first (`openssl rand -hex 32`) and place it in `.env` as `PW_API_TOKEN`, then run:

```bash
docker compose up --build -d
```

The app is available at `http://127.0.0.1:18010` (`PW_HOST_PORT` overrides the host port) and persists its database/backups in `./data`. Keep it on localhost, a trusted LAN, or Tailscale; it is designed for a single trusted user rather than public internet exposure.

The optional shared MCP network is configured separately:

```bash
docker network create pricewatch-mcp
docker compose -f compose.yaml -f compose.mcp.yaml up --build -d
```

For a URL prefix, set `PW_BASE_PATH=/tracker` in `.env` before building. Compose passes it to both the frontend build and backend. Native builds use `VITE_BASE_PATH=/tracker npm run build` and `PW_BASE_PATH=/tracker` on the server. Links, PWA assets, service-worker scope, and alert links follow that prefix.

The Docker health check uses `/api/v1/readyz` (with the configured prefix), which checks database access and the scheduler when it runs in-process.

See [Alerts and portability](docs/ALERTS_AND_PORTABILITY.md) for the alert inbox, background Web Push setup, approximate property locations, JSON configuration transfers, and CSV history exports.

## Development and verification

```bash
cd backend && uv run ruff check . && uv run pytest
cd frontend && npm run lint && npm run build && npm run test:unit
```

Browser verification (requires Chromium and its system libraries):

```bash
cd frontend
npx playwright install --with-deps chromium
npm run test:e2e
npm run test:e2e:integration
```

The integration suite starts isolated fixture backends and runs the built app at both the origin root and `/test-pricewatch`. It exercises search, tracking, price changes, delivery, the inbox, CSV downloads, and navigation without contacting real stores or Telegram.

Schema changes use Alembic from `backend/`:

```bash
uv run alembic upgrade head
uv run alembic revision --autogenerate -m "describe change"
```

Existing databases created before migrations should be backed up and marked at the baseline once with `uv run alembic stamp 0001_initial`. Fresh databases can run `upgrade head` directly.

See [Adding a source](docs/ADDING_A_SOURCE.md) and [Facebook Marketplace](docs/FACEBOOK_MARKETPLACE.md) for adapter-specific guidance, and [Backup and restore](docs/BACKUP_RESTORE.md) for the nightly backups and `pricewatch db restore`.
