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

The app is available on port 8000 and persists its database/backups in `./data`. Keep it on localhost, a trusted LAN, or Tailscale; it is designed for a single trusted user rather than public internet exposure.

## Development and verification

```bash
cd backend && uv run ruff check . && uv run pytest
cd frontend && npm run lint && npm run build
```

Schema changes use Alembic from `backend/`:

```bash
uv run alembic upgrade head
uv run alembic revision --autogenerate -m "describe change"
```

Existing databases created before migrations should be backed up and marked at the baseline once with `uv run alembic stamp 0001_initial`. Fresh databases can run `upgrade head` directly.

See [Adding a source](docs/ADDING_A_SOURCE.md) and [Facebook Marketplace](docs/FACEBOOK_MARKETPLACE.md) for adapter-specific guidance, and [Backup and restore](docs/BACKUP_RESTORE.md) for the nightly backups and `pricewatch db restore`.
