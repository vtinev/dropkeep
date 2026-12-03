# AI Development Guide (AGENTS.md)

This file defines the conventions, architecture, and verification rules for anyone developing PriceWatch with an AI coding agent.

## 1. Repository layout

- `backend/pricewatch/` - FastAPI backend, SQLAlchemy async models (SQLite + Alembic), APScheduler runner, Telegram bot, source adapters, and source-pack engine.
- `backend/tests/` - Pytest suite and scraped HTML/JSON fixtures (`backend/tests/fixtures/`). Never put test fixtures inside `backend/pricewatch/`.
- `frontend/` - React 19 + TypeScript (strict) + Vite + Tailwind CSS v4 + TanStack React Query SPA.
- `mcp/` - Optional local Model Context Protocol server (`pricewatch_mcp.py`) and its tests.
- `docs/` - User and developer guides (`INSTALL.md`, `FIRST_STORE.md`, `SOURCE_PACKS.md`, `ADDING_A_SOURCE.md`, `ARCHITECTURE.md`, `BACKUP_RESTORE.md`, `ALERTS_AND_PORTABILITY.md`, `FACEBOOK_MARKETPLACE.md`).
- `scripts/` - Container entrypoint, native setup script, and container smoke test.

## 2. Core invariants

- **No hardcoded default country or language.** Fresh installs start with 0 stores, `en-GB`, `UTC`, `EUR`. Country-specific UI (such as Property region filters or Promotions) appears only when a relevant store is installed.
- **Source packs are portable.** Do not bundle country-specific packs into `backend/pricewatch/packs/bundled/`; community packs live in [vtinev/pricewatch-packs](https://github.com/vtinev/pricewatch-packs).
- **Schema changes use Alembic.** Never rely on `create_all` for new columns/tables in existing databases. Add a migration under `backend/pricewatch/migrations/`.
- **Single-user security.** API endpoints require bearer token authentication (`require_token`). Never leak tokens into URLs or logs.
- **Respectful scraping.** Default rate limit is 1 request per 5 seconds per domain. Never bypass CAPTCHAs or anti-bot gates.

## 3. Coding and style rules

### Python (`backend/`)
- Format and lint with `ruff` (`uv run ruff check .` and `uv run ruff format --check .`).
- Respect the complexity ceiling (`max-complexity = 18`) and function length limit (`max-statements = 50`). Limits only go down, never up.
- Use descriptive variable names. Avoid cryptic single-letter names outside standard math/coordinate pairs (`x, y`, `a, b`) or public HTTP query parameters (`q`).
- Never silently swallow exceptions. Catch specific exception types, or log and document why a broad catch is an isolation boundary.
- Keep references to background `asyncio.Task` objects so they cannot be garbage-collected mid-run.

### TypeScript / React (`frontend/`)
- TypeScript `strict` mode is enabled; avoid `any`.
- Lint with `oxlint` (`npm run lint`) and format with Prettier (`npm run format:check`: no semicolons, single quotes, `printWidth: 110`).
- Keep page components modular; extract reusable cards, filters, and API types (`src/lib/apiTypes.ts`).

### Prose, comments, and UI copy
- Write clear, plain English.
- Use regular hyphens (`-`), not em dashes or en dashes, in prose, UI strings, comments, and docs (keep them only inside regexes or test data that match real external HTML).

### Git hygiene
- Write concise, imperative commit messages with a type prefix: `feat:` (new feature), `fix:` (bug fix), `docs:`, `refactor:`, `test:`, `ci:` or `chore:`. Versions and release notes come from these prefixes; add `!` (`feat!:`) for a breaking change.
- **Never** add `Co-Authored-By:` trailers or AI attribution lines to commits.
- Never commit `.env`, databases (`data/`), personal cookies, or unredacted scraped pages.

## 4. Required verification before finishing

Run the relevant checks before committing or opening a PR:

```bash
# Backend
cd backend && uv run ruff check . && uv run ruff format --check . && uv run pytest

# Frontend
cd frontend && npm run lint && npm run format:check && npm run build && npm run test:unit

# MCP (if mcp/ changed). The folder is named like the SDK package; -P keeps it off sys.path.
cd mcp && uv run --no-project --with "mcp>=1.9,<2" --with httpx --with pytest python -P -m pytest -p no:cacheprovider --rootdir=. .
```

For UI flow changes, also run Playwright E2E tests (`npm run test:e2e` and `npm run test:e2e:integration`).
