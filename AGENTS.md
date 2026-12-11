# AI Development Guide (AGENTS.md)

How to work on Dropkeep with an AI coding agent: layout, rules, and the check that decides when a task is done. Each top folder has its own `AGENTS.md` with a map and the rules for that code; read it before you edit there.

## 1. Repository layout

- `backend/` - FastAPI backend, SQLAlchemy async models (SQLite + Alembic), APScheduler runner, Telegram bot, source adapters, and source-pack engine. Guide: `backend/AGENTS.md`.
- `frontend/` - React 19 + TypeScript (strict) + Vite + Tailwind CSS v4 + TanStack React Query SPA. Guide: `frontend/AGENTS.md`.
- `mcp/` - Optional Model Context Protocol server, one file (`dropkeep_mcp.py`) plus its tests. Guide: `mcp/AGENTS.md`.
- `docs/` - User and developer guides (`INSTALL.md`, `FIRST_STORE.md`, `SOURCE_PACKS.md`, `ADDING_A_SOURCE.md`, `ARCHITECTURE.md`, `BACKUP_RESTORE.md`, `ALERTS_AND_PORTABILITY.md`, `FACEBOOK_MARKETPLACE.md`). Work waiting to be picked up: `docs/agents/BACKLOG.md`.
- `scripts/` - `check.sh` (the local check), `check-size.sh`, container entrypoint, native setup script, and container smoke test.

## 2. Core invariants

- **No hardcoded default country or language.** Fresh installs start with 0 stores, `en-GB`, `UTC`, `EUR`. Country-specific UI (such as Property region filters or Promotions) appears only when a relevant store is installed.
- **Source packs are portable.** Do not bundle country-specific packs into `backend/dropkeep/packs/bundled/`; community packs live in [vtinev/dropkeep-packs](https://github.com/vtinev/dropkeep-packs).
- **Schema changes use Alembic.** Never rely on `create_all` for new columns/tables in existing databases. Add a migration under `backend/dropkeep/migrations/versions/`.
- **Single-user security.** API endpoints require bearer token authentication (`require_token`). Never leak tokens into URLs or logs.
- **Respectful scraping.** Default rate limit is 1 request per 5 seconds per domain. Never bypass CAPTCHAs or anti-bot gates.

## 3. How to work a task

1. Run `scripts/check.sh` first. If it is already red, fix that or stop and report; never build on red.
2. Read the folder's `AGENTS.md` and the files the task names. Find code with `grep -rn`; do not open whole folders.
3. For a bug, write the failing test first, then the smallest change that makes it pass.
4. Run `scripts/check.sh` (or the one part you touched, then all of it before finishing).
5. If the task is in `docs/agents/BACKLOG.md`, move it to "Done" with the commit hash in the same change.

### Keeping your context small

- Test fixtures in `backend/tests/fixtures/` are saved web pages, some over 9,000 lines. Never read one whole: `grep -n` for the element you need.
- Source files stay under 600 lines (`scripts/check-size.sh`). The few older files above that are listed in `scripts/oversized.txt`; grep them for the function you need and read only that range.
- Do not read `package-lock.json`, `uv.lock`, `CHANGELOG.md` or anything in `data/`.

### Never do this to get green

- Loosen, skip or delete a test to make it pass. If a test is wrong, fix it and say why in the commit message.
- Raise a lint limit (`max-complexity`, `max-statements`) or add a file to `scripts/oversized.txt`. Split the function or file instead.
- Catch a broad exception to hide an error. Catch the specific type, or let it fail.
- Edit an existing migration. Add a new one.

## 4. Style rules

Language rules are in the folder guides. For the whole repo:

- Write clear, plain English in prose, comments, UI copy and commit messages.
- Use regular hyphens (`-`), not em dashes or en dashes, in prose, UI strings, comments, and docs (keep them only inside regexes or test data that match real external HTML).

### Git hygiene

- Write concise, imperative commit messages with a type prefix: `feat:` (new feature), `fix:` (bug fix), `docs:`, `refactor:`, `test:`, `ci:` or `chore:`. Versions and release notes come from these prefixes; add `!` (`feat!:`) for a breaking change.
- Sign off every commit (`git commit -s`); CI rejects pull request commits without a `Signed-off-by:` line.
- **Never** add `Co-Authored-By:` trailers or AI attribution lines to commits.
- Never commit `.env`, databases (`data/`), personal cookies, or unredacted scraped pages.

## 5. Required verification before finishing

A task is done when this passes:

```bash
scripts/check.sh            # size, backend (ruff, format, pytest), mcp tests, frontend (lint, format, build, unit)
scripts/check.sh backend    # or just one part: size | backend | frontend | mcp
```

For UI flow changes, also run the Playwright E2E tests (`npm run test:e2e` and `npm run test:e2e:integration` in `frontend/`).
