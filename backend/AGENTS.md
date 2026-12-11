# Backend guide

Python 3.12, FastAPI, SQLAlchemy async on SQLite, Alembic, APScheduler. Run everything from `backend/` with `uv run`. Repo-wide rules are in the root `AGENTS.md`.

## Map of `dropkeep/`

| Folder | What lives there |
|---|---|
| `api/app.py`, `api/routers/` | The FastAPI app and one router per area: `catalog` (products, offers, CSV export), `listings` (listing list, map, facets, live collection), `search`, `watches`, `sources`, `packs`, `promotions`, `lists`, `analytics`, `regional`, `setup`, `system`, `transfer`, `push`. Auth and shared query helpers: `api/deps.py`. |
| `core/` | Models (`models.py`), Pydantic schemas (`schemas.py`), enums, DB session (`db.py`), currency, text normalising, places. |
| `adapters/` | One module per store or site. `base.py` is the adapter interface and registry; `declarative/*.yaml` plus `declarative_engine.py` are the YAML adapters; `promo_*.py` are store-chain promotions. How to add one: `docs/ADDING_A_SOURCE.md`. |
| `packs/` | Portable source packs: schema, install service, remote catalogue. |
| `scraping/` | Polite fetching (`fetcher.py`, `ratelimit.py`, `cache.py`) and `pipeline.py`, which turns scraped items into stored offers and listings. |
| `tasks/` | `runner.py` runs a source or a watch; `scheduler.py` schedules them; `health.py`. |
| `watches/engine.py` | Decides which changes match a watch and queues alerts. |
| `promos/` | Promotions and brochures: `service.py` (refresh), `brochure_extract.py` (vision model reads PDFs), `brochure_layout.py` (image geometry), `categorize.py`, `query.py`. |
| `analytics/queries.py` | Price history, trends, deal scores. |
| `llm/` | Optional local model: embeddings, matching, extraction. Everything must still work without it. |
| `notify/` | Telegram, browser push, daily digest. `bot/` is the Telegram bot. |
| `migrations/versions/` | Alembic migrations, numbered `NNNN_name.py`. |
| `cli.py`, `config.py` | The `dropkeep` command and settings (`PW_*` environment variables). |

## Python rules

- Format and lint with ruff (`uv run ruff check .`, `uv run ruff format --check .`).
- Complexity ceiling `max-complexity = 18`, function length `max-statements = 50`. Limits only go down. When you hit one, extract a helper.
- Descriptive names. Single letters only for math or coordinate pairs (`x, y`) or public query parameters (`q`).
- Never silently swallow exceptions. Catch specific types, or log and document why a broad catch is an isolation boundary.
- Keep references to background `asyncio.Task` objects (`tasks.runner.spawn_background`) so they cannot be garbage-collected mid-run.

## Tests

- `uv run python -m pytest -q` runs all of them (about 10 s). One file: `uv run python -m pytest -q tests/test_x.py`.
- Async tests need no decorator (`asyncio_mode = "auto"`).
- `tests/conftest.py` points `PW_DATA_DIR` at a temporary folder and resets settings between tests.
- A test that needs a database imports the shared fixture: `from tests.test_reliability import database  # noqa: F401`.
- Adapter tests parse saved pages from `tests/fixtures/`. Those files are huge: grep them, never read them whole.
- Name tests after the behaviour they pin (`test_unknown_address_is_refused`), one behaviour per test.
