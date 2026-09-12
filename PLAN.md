# PriceWatch — Build Plan

A self-hosted web platform for searching and tracking products and real estate across Bulgarian retailers, secondhand markets, Amazon, and price aggregators — with price history analytics, configurable sources, local-LLM assistance, and Telegram notifications.

This document is the complete implementation plan. It is written to be executed phase by phase by a coding agent. Do not skip the acceptance criteria at the end of each phase.

---

## 1. Goals

- **Federated product search** across many sources: Bulgarian retailers (eMAG, Technopolis, Technomarket, Ozone, Ardes…), price aggregators (Pazaruvaj), secondhand markets (OLX.bg, Bazar.bg, Alo.bg), Amazon, eBay — extensible via a plugin/adapter system.
- **Watches & alerts**: watch a specific product (price drop / back in stock) or a *search* (notify when a new matching listing appears, e.g. on OLX). Delivered via Telegram: instant alerts + configurable daily digest.
- **Real estate module**: track listings from imot.bg, imoti.net, homes.bg, OLX, Alo.bg by saved criteria (location, price, m², rooms, type); notify on new listings and price drops.
- **Price analytics**: full price history per offer/listing, interactive graphs, cross-source comparison, aggregate trends (e.g. average €/m² for 2-bedroom flats in a district over time).
- **Local LLM** (Ollama, 7–14B class + embeddings) for: product matching/dedup across sources, attribute extraction from messy listing text, search-query understanding, and deal scoring.
- **Exceptionally clean UI**: minimal, fast, keyboard-friendly, dark/light.

## 2. Constraints & principles

- **Self-hosted, strictly free**: Docker Compose on the user's home machine (WSL2/Linux, NVIDIA GPU ≥8GB). No paid proxies or scraping APIs. Home residential IP is an asset — protect it with polite rate limits.
- **Single user** (the owner). Auth is a single shared token/password; the app is exposed only on LAN/Tailscale — never the public internet.
- **Personal-scale politeness**: low request rates, jitter, caching, honor per-site crawl budgets. This is a personal tracker, not a crawler farm. Prefer sitemaps/feeds/APIs over HTML scraping wherever they exist.
- **Currency**: Bulgaria uses EUR as of 2026 (fixed conversion 1 EUR = 1.95583 BGN). Store the original currency on every price point, but always compute and store a normalized `price_eur`. All charts and comparisons use EUR.
- **Everything configurable**: sources, schedules, rate limits, notification rules — all in config/DB, editable from the UI where reasonable.

## 3. Architecture

```
                      ┌────────────────────────────────────────────┐
                      │              docker compose                │
  Telegram  ◀────────▶│  bot (aiogram)                             │
                      │      │                                     │
  Browser   ◀────────▶│  frontend (React SPA, nginx)               │
                      │      │ REST                                │
                      │  api (FastAPI) ──── postgres (+pgvector)   │
                      │      │                   ▲                 │
                      │  redis (queue/cache)     │                 │
                      │      │                   │                 │
                      │  worker (Celery) ────────┘                 │
                      │   ├─ scraper tiers: curl_cffi → Scrapling  │
                      │   │    → Obscura → Camoufox                │
                      │   └─ LLM tasks ──── ollama (GPU)           │
                      │  beat (Celery beat scheduler)              │
                      └────────────────────────────────────────────┘
```

Services (one compose file):

| Service    | Image/build            | Role |
|------------|------------------------|------|
| `postgres` | `pgvector/pgvector:pg16` | Main DB + vector search |
| `redis`    | `redis:7-alpine`       | Celery broker, rate-limit buckets, HTTP cache |
| `api`      | build: `backend/`      | FastAPI REST API + serves OpenAPI |
| `worker`   | build: `backend/`      | Celery workers: scrape, match, notify (queues: `scrape`, `llm`, `notify`) |
| `beat`     | build: `backend/`      | Celery beat: per-source schedules from DB |
| `bot`      | build: `backend/`      | aiogram Telegram bot (long polling — no public webhook needed) |
| `ollama`   | `ollama/ollama` (GPU)  | Local LLM + embeddings |
| `frontend` | build: `frontend/` → nginx | React SPA, proxies `/api` to `api` |

Backend is **one Python package** with multiple entrypoints (api / worker / beat / bot) to avoid code duplication.

## 4. Tech stack

- **Backend**: Python 3.12, FastAPI, SQLAlchemy 2 + Alembic, Pydantic v2, Celery + Redis, httpx, loguru, uv (package manager).
- **Scraping** (tiered, see §6): `curl_cffi` (TLS-impersonating HTTP), `Scrapling` (adaptive parsing + stealth fetching), `Obscura` (fast Rust headless browser with stealth mode — the user explicitly wants this evaluated; it speaks CDP and is a drop-in for headless Chrome), `Camoufox` (hardened Firefox — strongest anti-fingerprinting, last-resort tier), `parsel`/`selectolax` for parsing, `price-parser` for prices.
- **LLM**: Ollama. Chat/extraction model: `qwen3:8b` (fits 8GB VRAM, strong multilingual incl. Bulgarian; fall back to `llama3.1:8b`). Embeddings: `bge-m3` (multilingual, excellent for Bulgarian ↔ English product text). Use Ollama's structured-output (JSON schema) mode for all extraction tasks. Store vectors in pgvector.
- **Frontend**: React 19 + TypeScript + Vite (SPA — simpler than Next.js since the API is separate), Tailwind CSS v4 + shadcn/ui, TanStack Query + TanStack Router, Recharts for charts, Leaflet + OpenStreetMap for the real-estate map, `cmdk` for the command palette.
- **Bot**: aiogram 3.x.
- **Testing**: pytest, respx/VCR-style recorded HTML fixtures per adapter, Playwright smoke test for the UI.

## 5. Data model (PostgreSQL)

All tables get `id` (UUID or bigserial), `created_at`, `updated_at`. Names below are the important columns only.

**Core catalog**

- `sources` — registry of scrapeable sites. `slug`, `name`, `kind` (`retailer|marketplace|aggregator|real_estate`), `base_url`, `country`, `enabled`, `tier` (default scrape tier 1–4), `config` JSONB (selectors/URLs/schedule overrides), `rate_limit_rps` (default 0.2 = 1 req/5s), `schedule_cron`, `last_run_at`, `last_status`.
- `products` — canonical product (the thing the user tracks), created by merging offers. `title`, `brand`, `model`, `category`, `attrs` JSONB (normalized specs), `image_url`, `embedding` vector(1024).
- `offers` — one product at one source. `product_id` (nullable until matched), `source_id`, `external_id`, `url`, `title` (raw), `seller`, `condition` (`new|used|refurb`), `first_seen_at`, `last_seen_at`, `is_active`, `raw` JSONB, `embedding` vector(1024).
- `price_points` — append-only history. `offer_id`, `observed_at`, `price` numeric, `currency`, `price_eur` numeric, `in_stock` bool, `shipping_eur` nullable. Index `(offer_id, observed_at)`. Insert only when price/stock changed **or** ≥24h since last point (so charts have a spine but the table stays small).

**Secondhand & real estate listings** (a listing is its own thing — never merged into a canonical product)

- `listings` — used for both secondhand goods and real estate. `source_id`, `external_id`, `url`, `kind` (`secondhand|real_estate`), `title`, `description`, `price`, `currency`, `price_eur`, `location` (text + `lat`/`lon` nullable), `images` JSONB, `attrs` JSONB (LLM-extracted: for real estate — `property_type`, `area_m2`, `rooms`, `floor`, `year_built`, `district`; for goods — `brand`, `model`, `condition_notes`), `status` (`active|removed|sold`), `first_seen_at`, `last_seen_at`, `embedding` vector(1024).
- `listing_price_points` — same shape as `price_points` but `listing_id`.

**Watching & notifying**

- `watches` — `type` (`product|search|real_estate`), `name`, `enabled`,
  - product watch: `product_id`, `target_price_eur` nullable, `notify_on` (`any_drop|below_target|restock`), `drop_threshold_pct` (default 5),
  - search watch: `query`, `source_ids` (empty = all), `filters` JSONB (price range, condition, category, location + radius),
  - real-estate watch: `criteria` JSONB (districts/cities, price min/max, m² min/max, rooms, property_type, max €/m²),
  - shared: `notify_instant` bool, `include_in_digest` bool.
- `notifications` — outbox/log. `watch_id`, `channel` (`telegram`), `payload` JSONB, `status` (`pending|sent|failed`), `sent_at`, `dedup_key` unique (prevents double-sends, e.g. `"{watch_id}:{listing_id}:new"`).
- `settings` — key/value JSONB singleton rows: telegram chat id, digest hour, quiet hours, default currency display, LLM model names.

**Ops**

- `scrape_runs` — `source_id`, `started_at`, `finished_at`, `status`, `items_found`, `items_new`, `items_changed`, `errors` JSONB. Powers the source-health UI.

## 6. Scraping framework (the heart of the project)

### 6.1 Tiered fetch strategy — always use the cheapest tier that works

| Tier | Tool | When |
|------|------|------|
| 0 | Feeds/APIs/sitemaps (httpx) | Site offers RSS, JSON API, or sitemap — always probe for these first when writing an adapter |
| 1 | `curl_cffi` (Chrome TLS impersonation) + selectolax | Plain HTML or JSON endpoints behind basic TLS fingerprinting (most BG retailers) |
| 2 | `Scrapling` stealth fetch | Sites with light JS-rendering or basic bot checks |
| 3 | `Obscura` (stealth build) | JS-heavy sites needing a real browser; cheap enough (~30MB/instance, fast startup) to run several sessions |
| 4 | `Camoufox` | Hardest fingerprinting targets (Amazon when tiers 1–3 fail). Use sparingly, low frequency |

Each source declares a default tier; the fetcher auto-escalates one tier on block-detection (403/429/captcha markers) for that run and records it in `scrape_runs`. Keep the fetcher behind a single interface (`fetch(url, tier, session) -> Response`) so tools can be swapped as the 2026 stealth landscape shifts.

### 6.2 Politeness layer (non-negotiable, protects the home IP)

- Per-domain token bucket in Redis (`rate_limit_rps` from `sources`), global concurrency cap (default 3 domains in parallel), randomized jitter ±40%, exponential backoff on 429/403 with a per-source cooldown (auto-disable source for N hours after repeated blocks + notify owner via Telegram).
- HTTP response cache in Redis (respect a per-source TTL, default 1h) so re-parses don't refetch.
- Persistent cookie/session store per source (SQLite or Redis) so browser tiers reuse warmed sessions.
- Identify honestly where it doesn't trigger blocks; never hammer search endpoints — prefer category/sitemap crawls on schedules.

### 6.3 Adapter (plugin) system — "configurable to add more"

Two ways to add a source, both discovered at startup from `backend/pricewatch/adapters/`:

1. **Declarative YAML adapter** (for simple HTML sites) — a YAML file defining: base URL, search URL template, listing-page URL pattern, CSS/XPath selectors for title/price/image/next-page, price locale. A generic engine executes it. This is what makes the platform extensible without code.
2. **Python adapter class** (for anything complex) implementing:

```python
class SourceAdapter(Protocol):
    slug: str
    kind: SourceKind          # retailer | marketplace | aggregator | real_estate
    default_tier: int
    def search(self, query: str, filters: Filters) -> Iterator[RawItem]: ...   # live federated search
    def crawl(self, watch: Watch | None) -> Iterator[RawItem]: ...             # scheduled crawl of watched queries/categories
    def fetch_item(self, url: str) -> RawItem: ...                             # refresh one offer/listing
```

`RawItem` is a Pydantic model (url, external_id, title, price, currency, image, attrs, posted_at). The pipeline (normalize → currency-convert → upsert offer/listing → append price point → match/dedup → trigger watch evaluation) is shared; adapters only produce `RawItem`s.

- **LLM-assisted extraction fallback**: if selectors fail (site redesign), a tier-2+ fetch grabs the page, strips it to readable text/DOM, and `qwen3:8b` extracts the `RawItem` fields via JSON schema. Mark the run `degraded` and flag the adapter in the UI for selector repair. This makes adapters self-healing.
- **Adapter dev kit**: a CLI (`pricewatch adapter test <slug> --query "..."`) that runs an adapter against live site or recorded fixtures and prints parsed items. Every adapter ships with ≥1 recorded HTML fixture + pytest.

### 6.4 Initial source catalog

**Aggregator (highest value-per-request — one scrape covers dozens of shops):**
- `pazaruvaj` — pazaruvaj.com (Bulgarian price comparison). Product pages list many retailer offers + it has its own price-history hints. Priority #1 adapter.

**Bulgarian retailers:** `emag` (emag.bg — biggest; has JSON endpoints behind the site), `technopolis` (technopolis.bg), `technomarket` (technomarket.bg), `ozone` (ozone.bg), `ardes` (ardes.bg), `jarcomputers` (jarcomputers.com), `plesio` (plesio.bg). Probe each for sitemap.xml / JSON APIs first (tier 0/1).

**Secondhand:** `olx` (olx.bg — dominant; has an unofficial JSON API used by its frontend — probe `/api/v1/offers`), `bazar` (bazar.bg), `alo` (alo.bg). `ebay` via the **official free eBay Browse API** (international secondhand, no scraping needed). *Optional/risky, later*: Facebook Marketplace (login-walled, high block risk to personal account — implement only behind an explicit opt-in, tier 4).

**Amazon:** `amazon_de` (primary for BG buyers) + `amazon_com`. Product-page-only refreshes (no search crawling), low frequency (2–4×/day per watched product), tier 1 with `curl_cffi` first (often works for product pages), escalate to tier 3/4 on block. Parse price, availability, seller.

**Real estate:** `imot` (imot.bg — largest), `imotinet` (imoti.net), `homes` (homes.bg), plus `olx` and `alo` real-estate categories via the same adapters with `kind=real_estate`. *Later*: address.bg, yavlena.com, ues.bg.

## 7. Matching, dedup & LLM tasks (all local via Ollama)

- **Offer → product matching**: embed normalized offer title+attrs (`bge-m3` → pgvector). Candidate search = top-10 cosine neighbors among `products`; then `qwen3:8b` judges "same product?" with a strict JSON verdict (`same|different|variant`) given both titles/attrs. ≥ high-confidence auto-merge; medium goes to a "Review matches" queue in the UI. This is how one canonical product shows offers from eMAG + Technopolis + Pazaruvaj + Amazon on a single chart.
- **Secondhand dedup**: same-source repostings (OLX sellers delete/repost to bump) detected via embedding similarity + same seller + similar price → linked, so a "new listing" alert doesn't fire for reposts.
- **Attribute extraction**: LLM extracts structured `attrs` from listing descriptions (critical for real estate: m², floor, rooms, year, district often live only in free text — and in Bulgarian).
- **Query understanding**: user types "iphone 15 pro 256 до 900лв втора ръка" → LLM parses into `{query, max_price_eur, condition, category}` to pre-fill federated search filters. (Nice-to-have; phase 7.)
- **Deal scoring** (nice-to-have): flag listings priced well below the rolling median for their matched product/criteria — "🔥 25% under typical price" in alerts.
- All LLM calls: Celery `llm` queue (bounded concurrency so the GPU isn't oversubscribed), JSON-schema outputs, temperature 0, every prompt versioned in `backend/pricewatch/llm/prompts/`.

## 8. Watch & alert engine

- After every pipeline upsert, evaluate affected watches (event-driven, not polling):
  - *product*: fire on `any_drop` ≥ threshold %, `below_target`, or restock. Compare against last **stable** price (ignore flapping).
  - *search*: fire when a new (non-repost) listing matches query filters. Matching = SQL filters + embedding similarity to the watch query above a threshold.
  - *real_estate*: fire on new listing matching criteria JSONB, or price drop on an already-matched listing.
- **Digest**: daily Celery beat task at the configured hour builds one Telegram message per user: watched-product price table (with ▲▼ vs yesterday), new listings count per watch, best deal of the day. Quiet hours suppress instant alerts (queued until morning).
- Dedup via `notifications.dedup_key`; failed sends retried with backoff.

## 9. Telegram bot (aiogram, long polling)

- **Pairing**: `/start <one-time-code>` (code shown in web UI Settings) binds the chat id. Bot refuses all other chats.
- **Commands**: `/watch <url|query>` (create watch from a pasted product URL or free-text query — LLM-parsed), `/list` (active watches, inline buttons to mute/delete), `/price <query>` (quick federated search, top 5 results), `/digest` (send digest now), `/mute 2h`.
- **Alert format**: photo card when image available — title, old→new price in EUR (+original currency), source badge, % change, deal score, buttons: [Open listing] [Open in PriceWatch] [Mute watch].

## 10. Frontend spec — "exceptionally clean"

Design rules: max ~2 accent colors, generous whitespace, system font stack or Inter, no dashboards-of-widgets clutter, every list keyboard-navigable, instant search-as-you-type (debounced), skeleton loaders, dark/light via `prefers-color-scheme` + toggle. Mobile-responsive (the user will open it from the phone via Telegram links).

Pages:

1. **Search** (home) — one big search bar (`⌘K` command palette too). Federated results stream in per-source (SSE) as adapters respond; filter chips (source, price, condition, category); each result card: image, title, price EUR, source badge, sparkline if history exists; actions: *Track* (creates product watch) / *Watch search*.
2. **Product detail** — canonical product header; **price-history chart** (Recharts line, per-source series toggles, 1M/3M/1Y/All ranges, min/max/avg annotations); offers table sorted by current price (source, seller, condition, stock, last checked); watch controls.
3. **Watches** — one list, grouped by type; per-watch status (last triggered, next check), inline edit, enable/disable, mute.
4. **Real estate** — split view: filter panel (criteria = exactly the watch `criteria` schema, so "Save as watch" is one click) + results list + **Leaflet map** with price pins; listing detail drawer with photo gallery, extracted attrs, price history, €/m² vs district median.
5. **Analytics** — trend explorer: pick a product / category / real-estate segment → aggregate charts (median price over time, €/m² by district, listing volume). Powered by SQL rollups (materialized views refreshed nightly), not client-side crunching.
6. **Sources** (admin) — source health table (from `scrape_runs`): last run, items, errors, block status; enable/disable, edit schedule & rate limit; "Add source" wizard for YAML adapters (paste URLs + selectors, live preview via the adapter test endpoint); "Review matches" queue for medium-confidence product merges.
7. **Settings** — Telegram pairing, digest hour, quiet hours, LLM model selection (dropdown of installed Ollama models), backup status.

## 11. API surface (FastAPI, `/api/v1`, bearer-token auth)

- `GET /search?q=&sources=&filters…` → SSE stream of per-source results; also triggers background persistence of results.
- `products`: `GET /products`, `GET /products/{id}` (with offers + history), `GET /products/{id}/history?range=`, `POST /products/{id}/merge` / `unmerge`.
- `listings`: `GET /listings?kind=&filters…`, `GET /listings/{id}`.
- `watches`: full CRUD + `POST /watches/{id}/test` (dry-run: what would match right now).
- `sources`: CRUD + `POST /sources/{id}/run` (manual scrape), `GET /sources/{id}/runs`.
- `analytics`: `GET /analytics/trends?…`.
- `settings`, `notifications` (log), `matches/review` (approve/reject).
- `GET /healthz` per service.

## 12. Scheduling defaults (all overridable per source/watch)

- Watched-product offer refresh: every 4h (Amazon: 2–4×/day).
- Secondhand & real-estate watch crawls: every 30–60 min (new-listing latency matters most here).
- Full category re-crawls (price-history breadth on aggregator): nightly.
- Digest: 08:30 daily. Rollup refresh + DB backup (`pg_dump` to `./backups`, keep 14): 03:00. Session warmup for browser tiers: before each crawl batch.

## 13. Repo layout

```
pricewatch/
├── docker-compose.yml        # all services; GPU reservation for ollama
├── .env.example              # TELEGRAM_BOT_TOKEN, API_TOKEN, POSTGRES_PASSWORD, OLLAMA_MODELS…
├── PLAN.md                   # this file
├── backend/
│   ├── pyproject.toml        # uv-managed
│   └── pricewatch/
│       ├── api/              # FastAPI app, routers, SSE
│       ├── bot/              # aiogram
│       ├── core/             # config, db, models (SQLAlchemy), schemas (Pydantic)
│       ├── scraping/         # fetcher tiers, politeness, cache, sessions, pipeline
│       ├── adapters/         # one module or yaml per source + fixtures/
│       ├── llm/              # ollama client, prompts/, matching, extraction
│       ├── watches/          # evaluation engine
│       ├── notify/           # telegram sender, digest builder
│       ├── analytics/        # rollup queries, materialized views
│       ├── tasks/            # celery app, task defs, beat schedule loader
│       └── cli.py            # `pricewatch` dev CLI (adapter test, backfill, etc.)
│   └── tests/
├── frontend/                 # Vite + React + TS, shadcn/ui
│   └── src/{routes,components,api,charts}/
└── docs/ADDING_A_SOURCE.md   # written in phase 2, kept current
```

## 14. Phased roadmap (execute in order; each phase ends green)

**Phase 0 — Scaffold (½ day)**
Repo, git init, docker-compose with postgres/redis/ollama, backend package with FastAPI `healthz`, frontend hello-world, Alembic wired, CI-ish: `make lint test` (ruff, pytest).
✅ *`docker compose up` → all containers healthy; `curl /api/v1/healthz` OK; `ollama run qwen3:8b` responds; `ollama pull bge-m3` done.*

**Phase 1 — Core domain (1–2 days)**
All §5 tables + migrations; pipeline skeleton (normalize/currency/upsert/price-point logic with unit tests — incl. the "insert only on change or 24h" rule and BGN→EUR conversion); sources registry seeded; bearer-token auth.
✅ *pytest green; can insert a fake offer via test and see correct price_points behavior.*

**Phase 2 — Scraping framework + first 3 adapters (2–4 days)**
Tiered fetcher (tiers 0–2 fully working; Obscura/Camoufox integrated behind the interface but allowed to be stubs until phase 6), politeness layer, adapter protocol + YAML engine + dev CLI + fixture testing. Adapters: **pazaruvaj**, **olx** (secondhand), **emag**. Write `docs/ADDING_A_SOURCE.md`.
✅ *`pricewatch adapter test olx --query "thinkpad"` prints real parsed items; scheduled crawl persists offers/listings + price points; fixtures tests green; rate limiter provably caps req/s in a test.*

**Phase 3 — Watches + Telegram (1–2 days)**
Watch engine (all 3 types), notifications outbox + dedup, aiogram bot with pairing + commands + alert cards + daily digest, quiet hours.
✅ *Creating a search watch for a cheap OLX query produces a real Telegram alert on next crawl; digest arrives at configured hour; no duplicate alerts across restarts.*

**Phase 4 — Frontend core (2–4 days)**
Search page with SSE federated results, product detail with price chart, watches page, sources health page, settings + Telegram pairing. Clean-UI rules from §10 enforced from the start.
✅ *Full flow in browser: search "iphone 15" → results from 3 sources → Track → watch visible → chart renders history.*

**Phase 5 — LLM matching & extraction (2–3 days)**
Embedding pipeline (backfill + on-ingest), pgvector indexes, offer→product matching with review queue UI, secondhand repost dedup, attribute extraction for listings. Bounded `llm` queue.
✅ *Same product from eMAG + Pazaruvaj auto-merges and shares one chart; a reposted OLX ad does NOT trigger a new-listing alert (test with fixtures); extraction pulls m²/rooms/floor from a Bulgarian real-estate description fixture.*

**Phase 6 — Real estate module (2–3 days)**
Adapters: **imot**, **imotinet**, **homes** (+ real-estate categories of olx/alo); geocoding district → lat/lon via offline district table + Nominatim (cached, 1 req/s); real-estate page with map + filters + saved-criteria watches; €/m² analytics.
✅ *A watch "Sofia, Lozenets, 2-стаен, ≤ €180k" alerts on a new imot.bg listing; map shows pins; €/m² by district chart renders.*

**Phase 7 — Breadth + hard targets (2–3 days)**
Adapters: **amazon_de/com** (product-page tracking incl. Obscura/Camoufox escalation path — this is where tiers 3/4 get finished), **bazar**, **alo**, **technopolis**, **technomarket**, **ozone**, **ardes**, **ebay** (official API). LLM query understanding in search. Self-healing LLM extraction fallback + degraded-adapter flagging.
✅ *A watched Amazon.de product updates price ≥2×/day for 3 consecutive days without manual intervention; breaking a fixture selector triggers the LLM fallback and a UI flag.*

**Phase 8 — Analytics & polish (1–2 days)**
Analytics page + materialized views, deal scoring in alerts, backups cron + restore doc, `README.md` (setup on fresh machine), Playwright smoke test, final UI pass (empty states, loading, mobile).
✅ *Fresh-machine setup from README works; trend chart over ≥2 weeks of collected data renders; restore from backup verified once.*

Phases 5 and 6 can run in parallel if desired; everything else is ordered.

## 15. Risks & mitigations

- **Site redesigns break adapters** → fixtures + `scrape_runs` health monitoring + LLM extraction fallback + Telegram alert to owner when a source degrades.
- **Blocks/captchas (esp. Amazon, OLX)** → tier escalation, warmed sessions, low frequency, per-source auto-cooldown. Accept that Amazon may occasionally gap — the chart tolerates missing points. If it ever becomes chronic, the pluggable fetcher leaves room to add a proxy tier later.
- **Obscura is young** (2026 project) → it sits behind the fetcher interface; if it misbehaves, Patchright/nodriver slot into tier 3 with no adapter changes.
- **GPU contention** (LLM queue vs. desktop use) → bounded concurrency, batch embeddings, and all LLM features are non-blocking enhancements — the pipeline works without them.
- **Home machine downtime** → beat catches up on next boot (crawls are idempotent upserts); missed digests just skip. Consider WSL2 auto-start + `restart: unless-stopped`.
- **Legal/ToS**: personal, low-volume, non-commercial use of public data; politeness layer enforced. Facebook Marketplace explicitly opt-in-only because it risks the personal account.
- **Data growth** → append-only tables with change-only inserts stay small at personal scale (est. <1GB/year); nightly rollups keep analytics fast.

## 16. Out of scope (for now)

Multi-user support, public hosting, mobile app (responsive web + Telegram cover it), paid data APIs (Keepa etc.), automated purchasing.
