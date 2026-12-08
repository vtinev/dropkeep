# Dropkeep

[![CI](https://github.com/vtinev/dropkeep/actions/workflows/ci.yml/badge.svg)](https://github.com/vtinev/dropkeep/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/vtinev/dropkeep?include_prereleases)](https://github.com/vtinev/dropkeep/releases)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)

**Self-hosted price, deal, and property tracker.** Search multiple stores at once, record price history, and get instant Telegram or browser alerts when prices drop or new listings appear.

![Dropkeep: RTX 5060 offers from three stores, a price history chart, a price-drop alert, a property map and store promotions. Also watches, deals, shopping lists, market analytics, no-code stores, brochures, optional local AI and an optional MCP server.](docs/images/dropkeep-readme.png)

> **Single-user & private by design** - runs on your own machine or home server with SQLite, no cloud account required.
>
> **Formerly PriceWatch.** Renamed in 0.2.0; existing installs keep their data. See [upgrading from PriceWatch](docs/INSTALL.md#everyday-tasks).
>
> **Status:** early release (0.x). Expect rough edges; store pages change, so individual stores can break between releases.

---

## How it works

```mermaid
flowchart LR
    A["Online Stores &<br/>Marketplaces"] -->|"Scheduled checks<br/>(Source Packs)"| B["Dropkeep<br/>(FastAPI + SQLite)"]
    B --> C["Web App<br/>(Search, History, Maps)"]
    B --> D["Alerts<br/>(Telegram & Web Push)"]
    E["Optional Local AI<br/>(Ollama / LM Studio)"] -.->|"Product matching &<br/>brochure extraction"| B
```

---

## What you can do

| Capability | Details |
| --- | --- |
| **Unified search** | Query multiple retailers, second-hand marketplaces, and property portals from one screen. |
| **Watches & price history** | Track a specific product URL or a saved search and see price trends over time. |
| **Instant alerts** | Get notified via Telegram or browser push notifications with quiet hours and daily digests. |
| **No-code source packs** | Add any HTML/JSON store in the UI with a live preview, or import community packs from [vtinev/dropkeep-packs](https://github.com/vtinev/dropkeep-packs). |
| **Optional local AI** | Connect Ollama or LM Studio for smarter product matching and leaflet/brochure extraction. |

---

## Quick start (Docker)

No git clone or build required.

### 1. Download the compose file

Save [`compose.release.yaml`](https://raw.githubusercontent.com/vtinev/dropkeep/main/compose.release.yaml) into an empty folder as `compose.yaml`:

```bash
mkdir dropkeep && cd dropkeep
curl -fsSL https://raw.githubusercontent.com/vtinev/dropkeep/main/compose.release.yaml -o compose.yaml
```

### 2. Start Dropkeep

```bash
docker compose up -d
docker compose logs dropkeep
```

### 3. Open and pair

Open `http://127.0.0.1:18010` and enter the **one-time pairing code** printed in the logs. A short setup wizard then asks for your language, timezone and currency and offers a first set of stores.

> New to Docker? See [Installing Dropkeep](docs/INSTALL.md) for a step-by-step walkthrough covering updates, backups, and uninstalling.

---

## Add your first stores

A fresh installation starts with **0 stores** and no assumed country. Under **Sources**, you can:

1. **Install a bundled pack** (practice bookshop or international marketplaces like Amazon and eBay).
2. **Import a community pack** from [vtinev/dropkeep-packs](https://github.com/vtinev/dropkeep-packs) (drag and drop any `.dropkeep.json` file).
3. **Add a store in the UI** using CSS selectors or JSON paths with a live product preview.

See [Your first store](docs/FIRST_STORE.md) and [Source packs](docs/SOURCE_PACKS.md) for details.

---

<details>
<summary><strong>Alternative installs (from source, native Python/Node, URL prefix, MCP)</strong></summary>

### Build from a clone (Docker)

```bash
git clone https://github.com/vtinev/dropkeep.git
cd dropkeep
docker compose up --build -d
docker compose logs dropkeep
```

Data and backups are stored in `./data`. Keep Dropkeep on localhost, a trusted LAN, or Tailscale.

### Native install (Python 3.12+, uv, Node.js 22+)

```bash
./scripts/setup.sh
cd backend && uv run dropkeep serve
```

Or step by step:

```bash
cd backend && uv sync --group dev && uv run dropkeep init
cd ../frontend && npm ci && npm run build
cd ../backend && uv run dropkeep serve
```

Then open `http://127.0.0.1:8000`. A native install has no pairing code: sign in with the API token that `dropkeep init` prints and stores as `PW_API_TOKEN` in `.env`.

For browser scraping tiers, run `uv sync --extra browser`; for Scrapling, `uv sync --extra stealth`.

### Generating a new pairing code or API token

Pairing codes expire after 10 minutes. Generate a new one at any time:

- Docker: `docker compose exec dropkeep dropkeep pair`
- Native: `cd backend && uv run dropkeep pair`

You can also set a fixed `PW_API_TOKEN` in `.env` (`openssl rand -hex 32`). See [SECURITY.md](SECURITY.md).

### Serving under a URL prefix

Set `PW_BASE_PATH=/tracker` in `.env` before building from a clone. Compose forwards it to both the frontend build and backend. The published image is built without a prefix.

### Optional MCP network

```bash
docker network create dropkeep-mcp
docker compose -f compose.yaml -f compose.mcp.yaml up --build -d
```

</details>

<details>
<summary><strong>Configuration reference (.env)</strong></summary>

Create a `.env` file next to your `compose.yaml`. Full defaults and examples are in [`.env.example`](.env.example).

| Purpose | Variables |
| --- | --- |
| Access and serving | `PW_API_TOKEN`, `PW_BIND` and `PW_HOST_PORT` (Docker), `PW_API_HOST` and `PW_API_PORT` (native) |
| Build options (clone builds only) | `PW_BASE_PATH`, `PW_PROXY_AUTH`, `PW_PROXY_LOGIN_URL`, `PW_INSTALL_WEB_PUSH` |
| Image version | `PW_IMAGE` (downloaded compose file), `PW_IMAGE_TAG` (clone) |
| Telegram and alert links | `PW_TELEGRAM_BOT_TOKEN`, `PW_PUBLIC_URL` |
| Local model provider | `PW_LLM_ENABLED`, `PW_LLM_PROVIDER`, `PW_OLLAMA_URL`, `PW_LM_STUDIO_URL`, `PW_LM_STUDIO_API_KEY`, `PW_LLM_MODEL`, `PW_EMBED_MODEL` |
| Brochure processing | `PW_LLM_VISION_MODEL`, `PW_LLM_VISION_TIMEOUT_SECONDS`, `PW_BROCHURE_EXTRACT_ENABLED` |
| Facebook session and eBay API keys (fallbacks; set them under each source on the Sources page instead) | `PW_FACEBOOK_COOKIE`, `PW_FACEBOOK_CITIES`, `PW_EBAY_CLIENT_ID`, `PW_EBAY_CLIENT_SECRET` |
| Regional preferences and alert times | `PW_TIMEZONE`, `PW_LOCALE`, `PW_DIGEST_HOUR`, `PW_DIGEST_MINUTE`, `PW_QUIET_HOURS_START`, `PW_QUIET_HOURS_END` |
| Deal alerts | `PW_DEAL_ALERTS_ENABLED`, `PW_DEAL_ALERTS_SCOPE`, `PW_DEAL_MIN_DISCOUNT_PCT` |
| Browser notifications | `PW_WEB_PUSH_ENABLED`, `PW_WEB_PUSH_SUBJECT` |

</details>

---

## Development

Developing with an AI coding agent? Read [AGENTS.md](AGENTS.md) for the repository conventions, style rules, and required checks.

```bash
# Backend
cd backend && uv run ruff check . && uv run ruff format --check . && uv run pytest

# Frontend
cd frontend && npm run lint && npm run format:check && npm run build && npm run test:unit
```

Database schema changes use Alembic from `backend/` (`uv run alembic upgrade head`).

## Documentation

- [Installing Dropkeep](docs/INSTALL.md)
- [Your first store](docs/FIRST_STORE.md)
- [Source Packs](docs/SOURCE_PACKS.md)
- [Adding a Source](docs/ADDING_A_SOURCE.md)
- [Alerts and Portability](docs/ALERTS_AND_PORTABILITY.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Backup and Restore](docs/BACKUP_RESTORE.md)
- [Facebook Marketplace](docs/FACEBOOK_MARKETPLACE.md)

## Responsible use & License

Dropkeep fetches public pages at low request rates for personal use. Follow each site's terms and applicable local law. Store names belong to their respective owners.

Licensed under the [GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0). You may use, change and share Dropkeep. If you distribute a changed version, or let other people use one over a network, you must publish its source under the same license. Releases up to and including 0.3.0 were published under the MIT License.

Source packs are separate: each declares its own license, and packs default to MIT so store rules can be shared freely.

"Dropkeep" and the Dropkeep logo identify this project. Forks are welcome, but must use a different name and logo so people can tell them apart from the original. Contributions are best sent here as pull requests.
