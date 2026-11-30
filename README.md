# PriceWatch

PriceWatch tracks products and property listings across stores and marketplaces and alerts you when prices or availability match your watches.

**Status** · Single-user, self-hosted, version 0.1.

## Features

- Search several sources together and track price history.
- Create watches for products, second-hand items, property and promotions.
- Receive browser or Telegram alerts and enrich results with an optional local model.
- Import and share store rules as source packs.

## Quick start with Docker

No clone or build is needed. Save
[compose.release.yaml](https://raw.githubusercontent.com/vtinev/pricewatch/main/compose.release.yaml)
into an empty folder as `compose.yaml`, then run:

```bash
docker compose up -d
docker compose logs pricewatch
```

The log shows the address and a one-time pairing code. [Installing PriceWatch](docs/INSTALL.md)
explains each step for people new to Docker, plus updating, backups and uninstalling.

### From a clone

```bash
docker compose up --build -d
docker compose logs pricewatch
```

The app is available at `http://127.0.0.1:18010` (`PW_HOST_PORT` overrides the host port) and persists its database/backups in `./data`. Keep it on localhost, a trusted LAN, or Tailscale; it is designed for a single trusted user rather than public internet exposure.

The optional shared MCP network is configured separately:

```bash
docker network create pricewatch-mcp
docker compose -f compose.yaml -f compose.mcp.yaml up --build -d
```

For a URL prefix, set `PW_BASE_PATH=/tracker` in `.env` before building. Compose passes it to both the frontend build and backend. Native builds use `VITE_BASE_PATH=/tracker npm run build` and `PW_BASE_PATH=/tracker` on the server. Links, PWA assets, service-worker scope, and alert links follow that prefix.

The Docker health check uses `/api/v1/readyz` (with the configured prefix), which checks database access and the scheduler when it runs in-process.

## Native install

Install Python 3.12+, uv and Node.js 22+, then run:

```bash
./scripts/setup.sh
cd backend && uv run pricewatch serve
```

To run the setup steps individually:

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

For browser scraping tiers, install `uv sync --extra browser`; for Scrapling, use `uv sync --extra stealth`. Obscura itself runs separately and is configured with `PW_OBSCURA_CDP_URL`.

## First run

Open the address for your installation and enter the one-time pairing code from the server logs. The code expires after ten minutes. To generate another, run `docker compose exec pricewatch pricewatch pair` (native install: `uv run pricewatch pair` in `backend/`). A native install made with `./scripts/setup.sh` also prints an API token, which the same screen accepts. You can also supply your own API token through `PW_API_TOKEN` (generate one with `openssl rand -hex 32`). See [Security](SECURITY.md).

## Configuration

Set these variables in a `.env` file next to your `compose.yaml` (or in the repository root for a clone). Defaults and examples are in [.env.example](.env.example).

| Purpose | Variables |
| --- | --- |
| Access and serving | `PW_API_TOKEN`, `PW_API_HOST`, `PW_HOST_PORT`, `PW_BASE_PATH`, `PW_PROXY_AUTH`, `PW_PROXY_LOGIN_URL` |
| Telegram and alert links | `PW_TELEGRAM_BOT_TOKEN`, `PW_PUBLIC_URL` |
| Local model provider | `PW_LLM_ENABLED`, `PW_LLM_PROVIDER`, `PW_OLLAMA_URL`, `PW_LM_STUDIO_URL`, `PW_LM_STUDIO_API_KEY`, `PW_LLM_MODEL`, `PW_EMBED_MODEL` |
| Brochure processing | `PW_LLM_VISION_MODEL`, `PW_LLM_VISION_TIMEOUT_SECONDS`, `PW_BROCHURE_EXTRACT_ENABLED` |
| Facebook session | `PW_FACEBOOK_COOKIE` |
| Regional preferences and alert times | `PW_TIMEZONE`, `PW_LOCALE`, `PW_DIGEST_HOUR`, `PW_DIGEST_MINUTE`, `PW_QUIET_HOURS_START`, `PW_QUIET_HOURS_END` |
| Deal alerts | `PW_DEAL_ALERTS_ENABLED`, `PW_DEAL_ALERTS_SCOPE`, `PW_DEAL_MIN_DISCOUNT_PCT` |
| Browser notifications | `PW_INSTALL_WEB_PUSH`, `PW_WEB_PUSH_ENABLED`, `PW_WEB_PUSH_SUBJECT` |
| Optional geocoding service | `PW_GEOCODING_URL`, `PW_GEOCODING_USER_AGENT` |

## Sources and source packs

A new installation has no stores. Add them under Sources: install a bundled pack, import a file someone shared, or add a store yourself through a form with a live preview. Stores can be exported, all together or a few at a time, as files to share. Start with [Your first store](docs/FIRST_STORE.md); [Source packs](docs/SOURCE_PACKS.md) has the details and file format.

What packs can and cannot do: any shop with ordinary HTML pages or a JSON API can be added through the form, without code. Shops that need a login, only work in a full browser, or publish offers as brochure PDFs need a Python adapter written by a developer; see [Adding a source](docs/ADDING_A_SOURCE.md).

Bundled packs cover a practice bookshop and international marketplaces (Amazon and eBay). None is installed automatically.

## Responsible use

PriceWatch fetches public pages at low request rates for personal use. Follow each site's terms and applicable local law. Facebook Marketplace requires your own session cookie and is disabled by default. Store names belong to their respective owners. PriceWatch is independent of those stores.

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

## Documentation

- [Installing PriceWatch](docs/INSTALL.md)
- [Your first store](docs/FIRST_STORE.md)
- [Adding A Source](docs/ADDING_A_SOURCE.md)
- [Alerts And Portability](docs/ALERTS_AND_PORTABILITY.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Backup Restore](docs/BACKUP_RESTORE.md)
- [Facebook Marketplace](docs/FACEBOOK_MARKETPLACE.md)
- [Source Packs](docs/SOURCE_PACKS.md)

## License

[MIT](LICENSE).
