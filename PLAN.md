# PriceWatch — Build Plan

> Reconciled with the implementation on 2026-09-12. Sections 3–6, 11–15 describe what actually shipped; §1–2 are the original goals and constraints, which still hold.

A self-hosted web platform for searching and tracking products and real estate across Bulgarian retailers, secondhand markets, Amazon, eBay and price aggregators — with price history analytics, configurable sources, local-LLM assistance, and Telegram notifications.

---

## 1. Goals

- **Federated product search** across many sources: Bulgarian retailers (eMAG, Technopolis, Technomarket, Ozone, Ardes…), price aggregators (Pazaruvaj), secondhand markets (OLX.bg, Bazar.bg, Alo.bg), Amazon, eBay — extensible via a plugin/adapter system.
- **Watches & alerts**: watch a specific product (price drop / back in stock) or a *search* (notify when a new matching listing appears, e.g. on OLX). Delivered via Telegram: instant alerts + configurable daily digest.
- **Real estate module**: track listings from imot.bg, imoti.net, homes.bg, OLX, Alo.bg by saved criteria (location, price, m², rooms, type); notify on new listings and price drops.
- **Price analytics**: full price history per offer/listing, interactive graphs, cross-source comparison, aggregate trends (e.g. average €/m² for 2-bedroom flats in a district over time).
- **Local LLM** (7–14B class + embeddings) for: product matching/dedup across sources, attribute extraction from messy listing text, search-query understanding, and deal scoring.
- **Exceptionally clean UI**: minimal, fast, keyboard-friendly, dark/light.

## 2. Constraints & principles

- **Self-hosted, strictly free**: runs on the user's home machine (WSL2/Linux, NVIDIA GPU ≥8GB). No paid proxies or scraping APIs. Home residential IP is an asset — protect it with polite rate limits.
- **Single user** (the owner). Auth is a single shared bearer token; the app is exposed only on localhost/LAN/Tailscale — never the public internet.
- **Personal-scale politeness**: low request rates, jitter, caching, honor per-site crawl budgets. Prefer sitemaps/feeds/APIs over HTML scraping wherever they exist.
- **Currency**: Bulgaria uses EUR as of 2026 (fixed conversion 1 EUR = 1.95583 BGN). Store the original currency on every price point, but always compute and store a normalized `price_eur`. All charts and comparisons use EUR.
- **Everything configurable**: sources, schedules, rate limits, notification rules — in config/DB, editable from the UI where reasonable.
- **LLM is an enhancement, never a dependency**: matching, extraction and query parsing all have deterministic fallbacks so the tracker works with no model loaded.

## 3. Architecture (as shipped)

One Python process runs everything. The original design (Postgres + pgvector, Redis, Celery workers, separate bot container) was dropped: at single-user scale the operational cost of extra services outweighed the benefit.

```
  Telegram  ◀──▶  ┌──────────────── pricewatch serve ────────────────┐
                  │  aiogram bot (long polling, in-process task)      │
  Browser   ◀──▶  │  FastAPI  /api/v1  +  serves frontend/dist (SPA) │
                  │     │                                             │
                  │  APScheduler (source crawls, watch checks,        │
                  │     │          outbox flush, digest, housekeeping)│
                  │     ▼                                             │
                  │  scraping: tiered fetcher → adapters → pipeline   │
                  │     │  (rate limiter + on-disk HTTP cache)        │
                  │     ▼                                             │
                  │  SQLite  data/pricewatch.db  (embeddings as blobs)│
                  └───────────────┬───────────────────────────────────┘
                                  ▼ HTTP
                        LM Studio or Ollama (optional, GPU)
```

- `pricewatch serve` = API + scheduler + bot + static SPA. Set `PW_RUN_SCHEDULER=0` / `PW_RUN_TELEGRAM=0` to split them out (`pricewatch worker`, `pricewatch bot`).
- `compose.yaml` builds a single container (multi-stage Dockerfile: Node builds the SPA, Python image serves it) with `./data` mounted for the DB and backups.
- Postgres remains possible (`uv sync --extra postgres`, `PW_DATABASE_URL=postgresql+asyncpg://…`) but is untested in production.

## 4. Tech stack

- **Backend**: Python 3.12, FastAPI, SQLAlchemy 2 (async, aiosqlite) + Alembic, Pydantic v2, APScheduler, httpx, sse-starlette, loguru, typer/rich CLI, uv.
- **Scraping**: `curl_cffi` (Chrome TLS impersonation, falls back to httpx), `Scrapling` (extra `stealth`), `Obscura` over CDP via Playwright and `Camoufox` (extra `browser`), `selectolax` for parsing, `price-parser`, `rapidfuzz` for lexical matching.
- **LLM**: provider abstraction in `llm/client.py` supporting **Ollama** (`/api/generate`, `/api/embed`) and **LM Studio** (OpenAI-compatible `/v1/chat/completions`, `/v1/embeddings`). All generation uses JSON-schema structured output at temperature 0 behind a bounded semaphore (`PW_LLM_CONCURRENCY=2`). Defaults: chat `qwen3:8b`, embeddings `bge-m3` (1024-d). When no backend is reachable, embeddings fall back to a deterministic hashed vector of the same dimension so matching stays lexical rather than broken.
- **Vector search**: embeddings stored as float32 blobs in SQLite; top-k cosine is a brute-force numpy scan (sub-millisecond at tens of thousands of rows). No pgvector.
- **Frontend**: React 19 + TypeScript + Vite, Tailwind CSS v4, TanStack Query, a small in-house router (`lib/router.tsx`), Recharts, Leaflet + react-leaflet, PWA manifest/service worker, ⌘K command palette.
- **Bot**: aiogram 3.
- **Testing**: pytest (+ respx), recorded HTML/JSON fixtures per adapter, Playwright e2e for the watch flow, oxlint for the frontend.

## 5. Data model (SQLite; JSON columns become JSONB on Postgres)

All tables have integer `id`; most carry `created_at` / `updated_at`.

**Sources & runs**
- `sources` — `slug`, `name`, `kind` (`retailer|marketplace|aggregator|real_estate`), `base_url`, `country`, `enabled`, `default_tier`, `rate_limit_rps` (0.2), `cache_ttl_seconds` (3600), `schedule_minutes`, `config` JSON, health: `last_run_at`, `last_status`, `consecutive_blocks`, `cooldown_until`, `needs_attention` (selectors failed / LLM fallback carried the run). Rows are seeded from adapters and user-editable.
- `scrape_runs` — `source_id`, `trigger` (`schedule|manual|search`), `started_at`, `finished_at`, `status` (`running|ok|degraded|blocked|error`), `tier_used`, `items_found/new/changed`, `requests_made`, `used_llm_fallback`, `errors` JSON, `notes`.

**Catalog**
- `products` — canonical product: `title`, `normalized_title`, `brand`, `model`, `category`, `attrs` JSON, `image_url`, `embedding` blob.
- `offers` — one product at one source: `source_id`, `product_id` (nullable until matched), `external_id` (unique per source), `url`, `title`, `normalized_title`, `image_url`, `seller`, `condition`, `current_price`, `currency`, `current_price_eur`, `shipping_eur`, `in_stock`, `first_seen_at`, `last_seen_at`, `last_price_change_at`, `is_active`, `raw` JSON, `embedding`.
- `match_candidates` — medium-confidence offer→product merges awaiting review: `offer_id`, `product_id`, `similarity`, `verdict`, `reason`, `status` (`pending|approved|rejected`).

**Listings** (secondhand goods and real estate; never merged into products)
- `listings` — `source_id`, `kind` (`secondhand|real_estate`), `external_id`, `url`, `title`, `description`, `seller`, `condition`, `price`, `currency`, `price_eur`, `location`, `city`, `district`, `lat`, `lon`, promoted real-estate columns `property_type`, `area_m2`, `rooms`, `floor`, `total_floors`, `year_built`, `price_per_m2_eur`, `images` JSON, `attrs` JSON, `raw` JSON, `embedding`, `status` (`active|removed|sold`), `posted_at`, `first_seen_at`, `last_seen_at`, `last_price_change_at`, `duplicate_of_id` (repost detection).

**Price history**
- `price_points` — one table for both subjects: exactly one of `offer_id` / `listing_id` (check constraint), `observed_at`, `price`, `currency`, `price_eur`, `shipping_eur`, `in_stock`. A row is written only when price/stock changed **or** ≥24h since the last point.

**Watching & notifying**
- `watches` — `type` (`product|search|real_estate`), `name`, `enabled`; product: `product_id`, `target_price_eur`, `notify_on` (`any_drop|below_target|restock`), `drop_threshold_pct`; search/real-estate: `query`, `source_ids` (empty = all), `criteria` JSON; shared: `notify_instant`, `include_in_digest`, `muted_until`, `check_interval_minutes` (60), `last_checked_at`, `last_triggered_at`.
- `notifications` — outbox: `watch_id`, `channel`, `event` (`new_listing|price_drop|restock|digest`), `dedup_key` (unique — prevents double-sends across restarts), `payload` JSON, `status` (`pending|sent|failed|suppressed`), `attempts`, `error`, `sent_at`.
- `settings` — key/value JSON for runtime-editable config (LLM provider/models, digest time, quiet hours, Telegram chat id, drop threshold). Values override `.env` at startup.

## 6. Scraping framework

### 6.1 Tiered fetch — cheapest tier that works (`scraping/fetcher.py`)

| Tier | Enum | Tool | Notes |
|------|------|------|-------|
| 0 | `feed` | httpx | sitemap / RSS / official JSON API (homes.bg, eBay Browse API) |
| 1 | `http` | curl_cffi → httpx | Chrome TLS impersonation; most BG retailers, OLX, imot, Amazon product pages |
| 2 | `stealth_http` | Scrapling | light JS / basic bot checks (Ardes) |
| 3 | `browser` | Obscura via Playwright CDP | JS-heavy storefronts (Ozone, imoti.net); `PW_OBSCURA_CDP_URL` |
| 4 | `hardened_browser` | Camoufox | last resort |

Each source declares a default tier; on block detection (403/429/captcha markers) the fetcher escalates one tier for that run and records `tier_used`. Tiers above 1 are optional dependencies — a missing one raises `TierUnavailable` and is skipped, so a minimal install still runs every adapter that does not truly need a browser.

### 6.2 Politeness layer (`scraping/ratelimit.py`, `scraping/cache.py`)

- Per-domain token bucket (`rate_limit_rps`, default 1 req/5s), global cap of 3 concurrent domains, ±jitter, retries with backoff (`PW_MAX_RETRIES=3`).
- After `PW_BLOCK_COOLDOWN_THRESHOLD=3` consecutive blocked runs a source is put in cooldown for `PW_BLOCK_COOLDOWN_HOURS=6` and the owner is told on Telegram.
- On-disk HTTP response cache in `data/` with per-source TTL; purged nightly.
- Detail pages are fetched only for watched items, never for whole result pages.

### 6.3 Adapters (`adapters/`, see `docs/ADDING_A_SOURCE.md`)

Two kinds, both auto-discovered at startup:

1. **Declarative YAML** in `adapters/declarative/<slug>.yaml` (currently `emag`, `bazar`) — search URL template, CSS selectors, price locale; executed by `declarative_engine.py`; add one by dropping a YAML file in that folder (`docs/ADDING_A_SOURCE.md`).
2. **Python** `BaseAdapter` subclasses with `search(query, filters)`, `crawl(...)`, `fetch_item(url)` async generators yielding `RawItem`.

The shared pipeline (`scraping/pipeline.py`) normalises → converts currency → upserts offer/listing → appends price point → matches/dedups → evaluates watches. Adapters set `self.degraded = True` when selectors match nothing on a successful fetch; the run is recorded `degraded`, and the source gets `needs_attention`.

Dev kit: `pricewatch adapter list|test|validate|snapshot|run`.

### 6.4 Source catalog (19 adapters)

| Kind | Sources |
|------|---------|
| Aggregator | `pazaruvaj` |
| Retailers | `emag` (YAML), `technopolis`, `technomarket`, `ozone`, `ardes`, `jarcomputers`, `plesio` |
| Secondhand | `olx`, `bazar` (YAML), `alo`, `ebay` (Browse API when `PW_EBAY_CLIENT_ID/SECRET` set, else public HTML), `facebook_marketplace` (opt-in, needs `PW_FACEBOOK_COOKIE`) |
| Amazon | `amazon_de`, `amazon_com` (product-page refresh only, 1 req/10s) |
| Real estate | `imot`, `imotinet`, `homes`, `facebook_real_estate` (opt-in), plus real-estate categories of `olx`/`alo` |

## 7. Matching, dedup & LLM tasks (`llm/`)

- **Offer → product** (`matching.py`): embedding top-k cosine candidates, then a blend of lexical score, model-code overlap and price compatibility; an optional LLM judge returns `same|variant|different`. High confidence auto-merges, medium goes to `match_candidates` for review in the Sources page, low creates a new product.
- **Repost detection** (`detect_repost`): same source + same seller + similar title/price → `duplicate_of_id`, so "new listing" alerts do not fire for bumped ads.
- **Attribute extraction** (`extraction.py`): regex first (`extract_real_estate_regex` handles m², rooms, floor, year in Bulgarian), LLM JSON-schema extraction on top when available.
- **Query understanding** (`parse_query`): "iphone 15 pro 256 до 900лв втора ръка" → query + `Filters`; regex fallback.
- **Deal scoring** (`analytics/queries.py::score_listing_deal`): listing price vs. rolling median for its segment; surfaced in alerts and the Deals page.

## 8. Watch & alert engine (`watches/engine.py`)

Event-driven: every pipeline upsert produces `ChangeEvent`s that are evaluated against enabled watches.
- *product*: `any_drop` ≥ threshold %, `below_target`, `restock`.
- *search*: new non-repost listing/offer matching query + criteria (price range, condition, excluded words, excluded sellers, sources).
- *real_estate*: new listing or price drop matching `criteria` (cities/districts, price, m², rooms, property type, max €/m²).

Matches become `notifications` rows keyed by `dedup_key`; a 1-minute outbox job sends them. Quiet hours (`22:00–08:00` default) mark instant alerts `suppressed` and roll them into the digest. `POST /watches/{id}/test` dry-runs a watch; `backfill_watch` seeds a new watch with recent matches.

## 9. Telegram bot (`bot/`)

Runs in-process as an asyncio task when `PW_TELEGRAM_BOT_TOKEN` is set. Pairing: `/telegram/pair` in Settings issues a one-time code; the bot binds the chat id and refuses other chats. Commands: `/help`, `/list`, `/watch <url|query>`, `/price <query>`, `/digest`, `/mute [hours]`, `/unmute`, `/status`. Alerts carry title, old→new EUR price, source, % change, deal score and links.

## 10. Frontend (`frontend/src/routes/`)

Design rules: two accent colours max, system font stack, keyboard navigable, skeleton loaders, dark/light via `prefers-color-scheme` + toggle, responsive, installable PWA.

Pages: **Search** (SSE federated results streaming per source, filter chips, Track / Watch search), **Product** (per-source price-history chart, offers table, watch controls), **Watches** (grouped by type; edit, enable, mute, test), **Property** (criteria panel = watch `criteria` schema, list + Leaflet map, listing drawer, €/m² vs district), **Deals**, **Analytics** (real-estate trend, districts), **Sources** (health from `scrape_runs`, enable/disable, schedule & rate limit, match review queue), **Settings** (token, Telegram pairing, digest/quiet hours, LLM provider & models, backup/housekeeping). A ⌘K command palette jumps between pages and actions.

## 11. API surface (`/api/v1`, bearer token; `readyz` is public)

- **search**: `GET /search/stream` (SSE), `GET /search/stored`.
- **catalog**: `POST /track-url`; `GET /products`, `GET /products/{id}`, `GET /products/{id}/history`, `POST /offers/{id}/detach`; `GET /matches`, `POST /matches/{id}/{approve|reject}`; `GET /listings`, `GET /listing-facets`, `GET /listing-map`, `GET /listings/collect/stream`, `GET /listings/{id}`.
- **watches**: CRUD on `/watches`, `POST /watches/{id}/mute`, `/test`, `/run`; `GET /notifications`, `POST /notifications/flush`.
- **sources**: `GET /sources`, `GET /sources/health`, `PATCH /sources/{id}`, `POST /sources/{id}/run`, `POST /sources/sync`.
- **analytics**: `GET /analytics/overview`, `/real-estate/trend`, `/real-estate/districts`, `/deals`.
- **system**: `GET|PATCH /settings`; `POST /telegram/configure`, `/pair`, `/test`, `GET /telegram/status`; `GET /llm/status`, `POST /llm/reindex`; `POST /maintenance/housekeeping`, `/backup`.

## 12. Scheduling defaults (APScheduler, all per-source/per-watch overridable from the UI)

- Source crawls (`schedule_minutes`, ±20% jitter): olx 60 · ebay 120 · pazaruvaj, emag, technopolis, technomarket, ozone, ardes, imot, homes, facebook 180 · alo, imotinet, jarcomputers, plesio 240 · amazon 360.
- Watch checks: `check_interval_minutes` (default 60, minimum 10), staggered on startup.
- Outbox flush: every minute. Digest: `PW_DIGEST_HOUR:MINUTE` (08:30). Housekeeping 03:00: mark stale offers/listings, purge HTTP cache, SQLite backup to `data/backups/` keeping 14.
- Runs abandoned by a crash are marked `error` ("interrupted before completion") on the next start.

## 13. Repo layout

```
pricewatch/
├── compose.yaml, Dockerfile     # single container
├── .env.example                 # PW_* settings; PW_API_TOKEN generated by `pricewatch init`
├── PLAN.md, README.md
├── data/                        # pricewatch.db, fx_rates.json, backups/ (git-ignored)
├── backend/
│   ├── pyproject.toml, alembic/ # uv-managed; 0001_initial migration
│   ├── pricewatch/
│   │   ├── api/                 # app.py, deps.py, routers/{search,catalog,watches,sources,analytics,system}
│   │   ├── bot/                 # aiogram main.py + in-process service.py
│   │   ├── core/                # config-driven db, models, schemas, enums, currency, text
│   │   ├── scraping/            # fetcher (tiers), ratelimit, cache, parse, pipeline
│   │   ├── adapters/            # Python adapters, declarative/*.yaml, fixtures/
│   │   ├── llm/                 # client (Ollama/LM Studio), embeddings, matching, extraction
│   │   ├── watches/engine.py
│   │   ├── notify/              # telegram outbox, digest
│   │   ├── analytics/queries.py
│   │   ├── tasks/               # runner (run_source, run_watch, housekeeping), scheduler
│   │   └── cli.py               # init, serve, worker, bot, status, digest, adapter/*, llm/*, db/*
│   └── tests/
├── frontend/                    # Vite + React + TS; src/{routes,components,lib}; e2e/ (Playwright)
└── docs/                        # ADDING_A_SOURCE.md, FACEBOOK_MARKETPLACE.md, BACKUP_RESTORE.md
```

## 14. Status

Phases 0–8 of the original roadmap (scaffold, core domain, scraping framework, watches + Telegram, frontend, LLM matching/extraction, real estate, breadth adapters, analytics/polish) are implemented and running against live data.

**Remaining / ideas**
- Location enrichment is now available through a configured Nominatim-compatible service, with explicit area lookup, cached district/city centroids, and accuracy labels; source coordinates remain preferred.
- `ozone` needs the `browser` extra (Obscura/Playwright) and has no fixture; `amazon_com` is disabled.
- Facebook Marketplace / real estate stay opt-in (cookie in env, disabled by default).
- Playwright e2e needs the Chromium system libraries (`npx playwright install-deps`).
- Postgres path is wired but untested.

## 15. Risks & mitigations

- **Site redesigns break adapters** → fixtures + `scrape_runs` health + `degraded`/`needs_attention` flags + LLM extraction fallback + Telegram alert to the owner.
- **Blocks/captchas (Amazon, OLX)** → tier escalation, low frequency, per-source cooldown. Amazon may gap occasionally; charts tolerate missing points. The fetcher interface leaves room for a proxy tier.
- **Obscura is young** → sits behind the fetcher interface; Patchright/nodriver could slot into tier 3 with no adapter changes.
- **GPU contention** → bounded LLM semaphore; every LLM feature has a deterministic fallback.
- **Single process, single SQLite file** → simple to back up (nightly copy, 14 kept) but no HA; `restart: unless-stopped` and stale-run recovery cover crashes. Scheduler jobs `coalesce` with a 10-minute misfire grace so a laptop resume does not fire everything at once.
- **Legal/ToS**: personal, low-volume, non-commercial use of public data; politeness layer enforced. Facebook opt-in only.
- **Data growth** → change-only price points keep the DB small (<1 GB/year at personal scale).

## 16. Out of scope

Multi-user support, public hosting, mobile app (responsive PWA + Telegram cover it), paid data APIs, automated purchasing.


## 17. Reliability and workflow improvements (2026-10-22)

- Property trends use recorded prices and per-observation area snapshots; one listing contributes once per period. Deal scoring constrains city/property type and exposes sample size.
- Backups use SQLite’s online backup API with integrity/foreign-key checks and atomic publication. Readiness checks database access and the in-process scheduler.
- URL-prefix support covers routing, search URLs, PWA assets, notifications, and service-worker cache isolation. Production worker caches carry a build-derived version.
- Docker uses the core Python lockfile; the shared MCP network is an optional Compose overlay.
- The alert inbox exposes rule snapshots, delivery attempts, failures, and retries. Optional background Web Push has its own durable delivery queue, retries, and expired-subscription cleanup.
- Product/search views show check times and unknown shipping. Product offers flag stale/source-health problems and retain unknown prices.
- Versioned JSON configuration transfers remap source/product IDs; product/property history can be downloaded as CSV.
- Regression coverage includes historical accuracy, schema upgrades, WAL restores, configuration transfers, channel independence, mute behavior, and service-worker scope. Real-backend Playwright coverage is configured at the origin root and a URL prefix.

Setup and practical limits are documented in `docs/ALERTS_AND_PORTABILITY.md`.
