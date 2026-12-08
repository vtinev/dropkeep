# /// script
# requires-python = ">=3.10"
# dependencies = ["mcp>=1.9,<2", "httpx>=0.27"]  # mcp 2.x renamed FastMCP
# ///
"""Dropkeep MCP server.

A thin MCP front for the Dropkeep REST API, so an assistant can ask what is
tracked, look up prices, history and current store promotions, search sources
live, and manage watches. It holds no state and imports nothing from the
backend; every tool is one or two authenticated HTTP calls, so it runs
anywhere that can reach the API.

Configuration (environment):
    DROPKEEP_URL          API root up to and including /api/v1,
                            e.g. http://dropkeep:8000/api/v1
    DROPKEEP_API_TOKEN    the PW_API_TOKEN of that instance
    DROPKEEP_PUBLIC_URL   optional public origin of the web app, e.g.
                            https://dropkeep.example.com; makes the relative
                            image links of brochure items absolute. Without it
                            those links are dropped.
    DROPKEEP_MCP_MAX_CHARS  cap on one tool result (default 30000)

Run:
    python dropkeep_mcp.py                 # stdio (default)
    python dropkeep_mcp.py --http 8765     # streamable HTTP on 127.0.0.1
    uv run dropkeep_mcp.py                 # stdio, deps resolved by uv
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import time
from typing import Any, Literal

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations


def _env(name: str, default: str) -> str:
    """Read DROPKEEP_*, falling back to the PRICEWATCH_* name used before the rename."""
    return os.environ.get(name) or os.environ.get(
        name.replace("DROPKEEP_", "PRICEWATCH_", 1), default
    )


API_URL = _env("DROPKEEP_URL", "http://127.0.0.1:18010/api/v1").rstrip("/")
API_TOKEN = _env("DROPKEEP_API_TOKEN", "")
PUBLIC_URL = _env("DROPKEEP_PUBLIC_URL", "").rstrip("/")
# Tool output goes straight into a model's context; cap it rather than let one
# broad query crowd out the conversation.
MAX_CHARS = int(_env("DROPKEEP_MCP_MAX_CHARS", "30000"))

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
DESTRUCTIVE = ToolAnnotations(
    readOnlyHint=False, destructiveHint=True, openWorldHint=False
)

Segment = Literal[
    "supermarket", "cash_carry", "diy", "home", "drugstore", "electronics"
]
Category = Literal[
    "groceries",
    "drinks",
    "household",
    "diy",
    "garden",
    "home",
    "electronics",
    "clothing",
    "kids",
    "pets",
    "auto",
    "other",
]
NotifyOn = Literal["any_drop", "below_target", "restock"]

# stderr is the MCP host's log; keep it to warnings, not one line per request.
logging.getLogger("httpx").setLevel(logging.WARNING)

mcp = FastMCP(
    "dropkeep",
    log_level="WARNING",
    instructions=(
        "Dropkeep tracks prices from the stores installed on this instance: "
        "store-chain promotions and brochures, tracked products across retailers, "
        "second-hand listings and real estate. Call list_sources to see which "
        "stores and countries are covered. Fields ending in _eur hold prices "
        "normalised to EUR, whatever currency the store charges in.\n"
        "Pick the tool by question:\n"
        "- groceries, drinks, household, DIY or 'what is on offer at <store>': "
        "search_promotions (instant). list_brochures for this week's leaflets.\n"
        "- a tracked product's price or history: list_products, get_product, "
        "product_history.\n"
        "- used items, apartments, houses, land: list_listings, real_estate_trend.\n"
        "- search_stored searches tracked offers and listings and also returns the "
        "top matching promotions.\n"
        "- search_live scrapes the shops now and takes up to a minute; use it only "
        "when stored data has nothing or the user wants current shop prices.\n"
        "- shopping lists: add_to_shopping_list with the id of a promotion, offer, "
        "listing or product from another tool's result (or a plain title), "
        "get_shopping_list to read one back.\n"
        "- adding or changing a store: source_definition_schema for the format, "
        "test_source to try a definition on the live site, create_source to "
        "install it, get_source and update_source to inspect and change one "
        "(on/off, schedule, rate limit, fetch tier, and the keys or options it "
        "needs). Secret values can be set but are never returned.\n"
        "Write tools change alerts or sources; confirm with the user before "
        "calling them."
    ),
)


class DropkeepError(RuntimeError):
    pass


def _client(timeout: float | httpx.Timeout = 30.0) -> httpx.AsyncClient:
    if not API_TOKEN:
        raise DropkeepError("DROPKEEP_API_TOKEN is not set for the MCP server")
    return httpx.AsyncClient(
        base_url=API_URL,
        headers={"Authorization": f"Bearer {API_TOKEN}"},
        timeout=timeout,
    )


def _params(**kwargs: Any) -> dict[str, Any]:
    out = {}
    for key, value in kwargs.items():
        if value is None or value == "" or value is False or value == []:
            continue
        if isinstance(value, list):
            value = ",".join(str(v) for v in value)
        out[key] = "true" if value is True else value
    return out


def _compact(value: Any) -> Any:
    """Drop empty fields so results spend context on content, not nulls."""
    if isinstance(value, dict):
        return {k: _compact(v) for k, v in value.items() if v not in (None, "", [], {})}
    if isinstance(value, list):
        return [_compact(v) for v in value]
    return value


def _render(data: Any) -> str:
    text = json.dumps(_compact(data), ensure_ascii=False, separators=(",", ":"))
    if len(text) > MAX_CHARS:
        text = (
            text[:MAX_CHARS]
            + f"... [truncated at {MAX_CHARS} chars; narrow the query or lower limit]"
        )
    return text


def _image(url: Any) -> str | None:
    """Absolute image link, or None when it is relative and no public URL is known."""
    if not isinstance(url, str) or not url:
        return None
    if url.startswith(("http://", "https://")):
        return url
    return f"{PUBLIC_URL}/{url.lstrip('/')}" if PUBLIC_URL else None


async def _call(method: str, path: str, *, params=None, body=None) -> Any:
    async with _client() as client:
        try:
            resp = await client.request(method, path, params=params, json=body)
        except httpx.HTTPError as exc:
            raise DropkeepError(f"Dropkeep is unreachable at {API_URL}: {exc}") from exc
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail", resp.text)
        except ValueError:
            detail = resp.text
        raise DropkeepError(f"Dropkeep returned {resp.status_code}: {detail}")
    if resp.status_code == 204 or not resp.content:
        return None
    return resp.json()


async def _request(method: str, path: str, *, params=None, body=None) -> str:
    data = await _call(method, path, params=params, body=body)
    return "ok" if data is None else _render(data)


# ── Overview and analytics ──────────────────────────────────────────────────


@mcp.tool(annotations=READ)
async def overview() -> str:
    """Summary of what Dropkeep tracks and how prices moved recently."""
    return await _request("GET", "/analytics/overview")


@mcp.tool(annotations=READ)
async def deals(hours: int = 24, limit: int = 10) -> str:
    """Tracked products and listings whose price dropped in the last `hours`, best first.

    For store-chain offers use search_promotions(sort="discount") instead.
    """
    return await _request(
        "GET", "/analytics/deals", params=_params(hours=hours, limit=min(limit, 50))
    )


@mcp.tool(annotations=READ)
async def real_estate_trend(
    city: str | None = None,
    district: str | None = None,
    property_type: str | None = None,
    rooms: int | None = None,
    range: Literal["1m", "3m", "6m", "1y", "all"] = "1y",
    granularity: Literal["day", "week", "month"] = "month",
) -> str:
    """Property price trend (EUR and EUR/m²) over time, optionally filtered."""
    return await _request(
        "GET",
        "/analytics/real-estate/trend",
        params=_params(
            city=city,
            district=district,
            property_type=property_type,
            rooms=rooms,
            range=range,
            granularity=granularity,
        ),
    )


@mcp.tool(annotations=READ)
async def real_estate_districts(city: str | None = None) -> str:
    """Per-district property price summary (listing counts, median EUR/m²) for a city."""
    return await _request(
        "GET", "/analytics/real-estate/districts", params=_params(city=city)
    )


# ── Store promotions and brochures ──────────────────────────────────────────


def _promotion(item: dict[str, Any]) -> dict[str, Any]:
    out = {
        k: v
        for k, v in item.items()
        if k not in ("image_url", "first_seen_at", "chain")
    }
    out["image_url"] = _image(item.get("image_url"))
    return out


@mcp.tool(annotations=READ)
async def search_promotions(
    q: str | None = None,
    chains: list[str] | None = None,
    segment: Segment | None = None,
    category: Category | None = None,
    min_discount: float | None = None,
    max_price_eur: float | None = None,
    hide_card_only: bool = False,
    when: Literal["now", "upcoming", "all"] = "now",
    sort: Literal["discount", "price", "ending", "newest"] = "discount",
    limit: int = 20,
    offset: int = 0,
) -> str:
    """Current store-chain promotions and brochure offers (instant).

    q: words in the product name, in the language the store uses (e.g. "кафе", "Lavazza").
    chains: store slugs such as ["lidl", "kaufland", "billa", "burlex"]; see
    promotion_facets for every store and its offer count.
    segment: a store group; category: a product group.
    when: "now" = valid today, "upcoming" = starts later, "all" = both.
    hide_card_only drops prices that need a loyalty card.
    Each item has price, old price, discount, unit, validity dates, the store
    link, and an `insight` comparing the price with its own history.
    """
    params = _params(
        q=q,
        chains=chains,
        segment=segment,
        category=category,
        min_discount=min_discount,
        hide_card_only=hide_card_only,
        when=when,
        sort=sort,
    )
    want = max(1, min(limit, 100))
    # The API has no price ceiling; over-fetch and filter here when one is set.
    params["limit"] = min(200, want * 4) if max_price_eur is not None else want
    params["offset"] = offset
    data = await _call("GET", "/promotions", params=params)
    items = [_promotion(i) for i in data.get("items", [])]
    if max_price_eur is not None:
        items = [
            i
            for i in items
            if i.get("price_eur") is not None and i["price_eur"] <= max_price_eur
        ]
    return _render(
        {
            "total": data.get("total"),
            "returned": len(items[:want]),
            "items": items[:want],
        }
    )


@mcp.tool(annotations=READ)
async def promotion_facets(
    q: str | None = None,
    segment: Segment | None = None,
    when: Literal["now", "upcoming", "all"] = "now",
) -> str:
    """Stores, categories and segments with offer counts for the given filters.

    Use it to learn the store slugs for search_promotions, and when the
    promotions were last refreshed.
    """
    data = await _call(
        "GET", "/promotions/facets", params=_params(q=q, segment=segment, when=when)
    )
    return _render(
        {
            "stores": [
                {
                    "slug": s.get("slug"),
                    "name": s.get("name"),
                    "segment": s.get("segment"),
                    "offers": s.get("count"),
                    "has_brochures": s.get("has_brochures"),
                }
                for s in data.get("stores", [])
            ],
            "categories": [
                {"key": c["key"], "label": c["label"], "offers": c["count"]}
                for c in data.get("categories", [])
            ],
            "segments": data.get("segments", []),
            "last_updated": data.get("last_updated"),
            "refreshing": data.get("refreshing"),
        }
    )


@mcp.tool(annotations=READ)
async def list_brochures(
    chains: list[str] | None = None,
    segment: Segment | None = None,
    when: Literal["now", "upcoming", "all"] = "now",
) -> str:
    """Store brochures (weekly leaflets) with validity dates and links to the PDF."""
    data = await _call(
        "GET", "/brochures", params=_params(chains=chains, segment=segment, when=when)
    )
    for b in data:
        b.pop("cover_url", None)
    return _render(data)


# ── Search ──────────────────────────────────────────────────────────────────


@mcp.tool(annotations=READ)
async def search_stored(
    q: str,
    kind: Literal["offer", "listing"] | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    limit: int = 20,
) -> str:
    """Search everything Dropkeep has already collected (instant, no scraping).

    Returns `results` from tracked retailer offers and listings (kind "offer"
    or "listing" narrows it) and, unless kind is set, the top matching
    store-chain `promotions` with their total. Prices are EUR.
    """
    results = await _call(
        "GET",
        "/search/stored",
        params=_params(
            q=q,
            kind=kind,
            min_price=min_price,
            max_price=max_price,
            limit=min(limit, 100),
        ),
    )
    for r in results or []:
        r.pop("image_url", None)
    out: dict[str, Any] = {"results": results or []}
    if kind is None:
        promos = await _call(
            "GET", "/promotions", params=_params(q=q, sort="price", limit=8)
        )
        items = [_promotion(i) for i in promos.get("items", [])]
        if min_price is not None:
            items = [i for i in items if (i.get("price_eur") or 0) >= min_price]
        if max_price is not None:
            items = [
                i
                for i in items
                if i.get("price_eur") is not None and i["price_eur"] <= max_price
            ]
        out["promotions"] = {
            "total": promos.get("total", 0),
            "items": items,
            "more": "use search_promotions for all of them"
            if promos.get("total", 0) > len(items)
            else None,
        }
    return _render(out)


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
async def search_live(
    q: str,
    sources: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    condition: Literal["new", "used"] | None = None,
    kind: str | None = None,
    limit: int = 20,
    timeout_seconds: int = 60,
) -> str:
    """Search the retailer and listing sites right now (slower; scrapes live).

    sources: comma-separated source slugs (see list_sources); omit for all enabled.
    Returns the results gathered from every source that answered within
    timeout_seconds, plus the per-source errors.
    """
    params = _params(
        q=q,
        sources=sources,
        min_price=min_price,
        max_price=max_price,
        condition=condition,
        kind=kind,
        limit=min(limit, 40),
    )
    budget = max(5, min(timeout_seconds, 180))
    deadline = time.monotonic() + budget
    per_source: dict[str, Any] = {}
    finished = False
    event = None
    async with _client(timeout=httpx.Timeout(30.0, read=budget)) as client:
        try:
            async with client.stream("GET", "/search/stream", params=params) as resp:
                if resp.status_code >= 400:
                    await resp.aread()
                    raise DropkeepError(
                        f"Dropkeep returned {resp.status_code}: {resp.text}"
                    )
                async for line in resp.aiter_lines():
                    if line.startswith("event:"):
                        event = line[6:].strip()
                    elif line.startswith("data:") and event == "results":
                        payload = json.loads(line[5:].strip())
                        per_source[payload["source"]] = (
                            {"error": payload["error"]}
                            if payload.get("error")
                            else payload.get("results", [])
                        )
                    elif line.startswith("data:") and event == "done":
                        finished = True
                        break
                    if time.monotonic() > deadline:
                        break
        except httpx.HTTPError as exc:
            if not per_source:
                raise DropkeepError(f"Live search failed: {exc}") from exc
    results = [r for v in per_source.values() if isinstance(v, list) for r in v]
    results.sort(key=lambda r: (r.get("price_eur") is None, r.get("price_eur") or 0))
    for r in results:
        r.pop("image_url", None)
    return _render(
        {
            "complete": finished,
            "sources_answered": sorted(per_source),
            "errors": {
                k: v["error"] for k, v in per_source.items() if isinstance(v, dict)
            },
            "results": results[: max(1, limit)],
        }
    )


_SOURCE_FIELDS = ("id", "slug", "name", "kind", "country", "enabled", "last_status")


@mcp.tool(annotations=READ)
async def list_sources(details: bool = False) -> str:
    """The retailer/listing sources Dropkeep can search: id, slug, name, kind, enabled.

    Slugs go to search_live(sources=...), ids to create_watch(source_ids=...).
    details=True returns every field, including run statistics.
    """
    data = await _call("GET", "/sources")
    if not details:
        data = [{k: s.get(k) for k in _SOURCE_FIELDS} for s in data]
    return _render(data)


FetchTierName = Literal["feed", "http", "stealth_http", "browser", "hardened_browser"]


async def _find_source(source: str | int) -> dict[str, Any]:
    """A source row by id, slug or exact name."""
    rows = await _call("GET", "/sources")
    text = str(source).strip()
    for row in rows:
        if (
            text in (str(row["id"]), row["slug"])
            or text.casefold() == row["name"].casefold()
        ):
            return row
    raise DropkeepError(
        f"No source matches {source!r}; call list_sources for ids and slugs"
    )


async def _definition(row: dict[str, Any]) -> dict[str, Any] | None:
    """The pack definition behind a source, when it came from a pack."""
    config = row.get("config") or {}
    if not config.get("pack_id"):
        return None
    for pack in await _call("GET", "/source-packs"):
        document = pack["document"]
        if document["id"] == config["pack_id"]:
            for definition in document["sources"]:
                if definition["id"] == config.get("definition_id"):
                    return definition
    return None


@mcp.tool(annotations=READ)
async def get_source(source: str) -> str:
    """One source in full: status, schedule, rate limit, fetch tier, its pack
    definition (rules), and the settings it needs.

    `source` is an id, slug or name from list_sources. Settings show their
    value, except secrets, which only say whether they are set. needs_setup
    lists required settings that are still empty; such a source does not run.
    """
    row = await _find_source(source)
    settings = await _call("GET", f"/sources/{row['id']}/settings")
    definition = await _definition(row)
    config = row.get("config") or {}
    return _render(
        {
            **{k: v for k, v in row.items() if k != "config"},
            "pack_id": config.get("pack_id"),
            "editable_rules": config.get("pack_id") == "local.stores",
            "definition": definition,
            "settings": settings["fields"],
            "settings_shared_with": settings["shared_with"],
            "needs_setup": settings["needs_setup"],
        }
    )


@mcp.tool(annotations=READ)
async def source_definition_schema() -> str:
    """JSON Schema of a source pack; a source definition is one item of `sources`.

    A definition names the site (id, name, country, base_url, kind), how to
    search it (adapter: html with CSS selectors, or json with JSON Pointers;
    search.url uses {query} and {page}), and optional `settings` it needs
    from whoever installs it (an API key, a cookie, a region). Rules use a
    setting as {settings.<id>} in search.url or in search.headers.
    """
    return _render(await _call("GET", "/source-packs/schema"))


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
async def test_source(
    definition: dict[str, Any],
    query: str = "",
    url: str | None = None,
    values: dict[str, str] | None = None,
) -> str:
    """Try a source definition on the live site without installing anything.

    Give a search `query`, or a product `url` to test the detail rules.
    `values` fills the definition's settings for this test only. An empty
    result comes with diagnostics (HTTP status, cards matched, empty fields)
    that say which selector to fix.
    """
    body = {"source": definition, "query": query, "url": url, "values": values or {}}
    data = await _call(
        "POST",
        "/source-packs/test",
        body={k: v for k, v in body.items() if v is not None},
    )
    data["items"] = [
        {
            k: item.get(k)
            for k in ("title", "url", "price", "currency", "in_stock", "posted_at")
        }
        for item in data.get("items", [])
    ]
    return _render(data)


@mcp.tool(annotations=WRITE)
async def create_source(
    definition: dict[str, Any],
    values: dict[str, str] | None = None,
    enabled: bool = True,
) -> str:
    """Install a source from a definition into the user's own pack, "My stores".

    A definition with the id of a source already in "My stores" replaces it,
    so this also edits those rules. Test it with test_source first. `values`
    sets the settings the definition declares (secrets are stored write-only).
    Returns the new source's id and slug, and needs_setup if a required
    setting is still empty.
    """
    body = {"source": definition, "values": values or {}, "activate": enabled}
    return _render(await _call("POST", "/source-packs/local/sources", body=body))


@mcp.tool(annotations=WRITE)
async def update_source(
    source: str,
    enabled: bool | None = None,
    schedule_minutes: int | None = None,
    rate_limit_rps: float | None = None,
    fetch_tier: FetchTierName | None = None,
    settings: dict[str, str] | None = None,
    definition: dict[str, Any] | None = None,
) -> str:
    """Change one source. Pass only what should change.

    - enabled: switch it on or off (sources are never deleted here).
    - schedule_minutes (10-10080), rate_limit_rps (requests per second), fetch_tier.
    - settings: values for the settings it declares, by id; "" clears one.
      Secrets are accepted but never returned.
    - definition: new rules, only for sources in "My stores" (see get_source's
      editable_rules); other packs are edited in the Sources page.
    """
    row = await _find_source(source)
    changes = {
        "enabled": enabled,
        "schedule_minutes": schedule_minutes,
        "rate_limit_rps": rate_limit_rps,
        "default_tier": fetch_tier,
    }
    changes = {k: v for k, v in changes.items() if v is not None}
    done: dict[str, Any] = {"source": row["slug"]}
    if definition is not None:
        config = row.get("config") or {}
        if config.get("pack_id") != "local.stores":
            raise DropkeepError(
                "Only sources in My stores can have their rules changed here"
            )
        if definition.get("id") != config.get("definition_id"):
            raise DropkeepError(
                f"The definition id must stay {config.get('definition_id')!r}"
            )
        saved = await _call(
            "POST",
            "/source-packs/local/sources",
            body={"source": definition, "activate": bool(row["enabled"])},
        )
        done["rules"] = "saved"
        done["needs_setup"] = saved["needs_setup"]
    if settings:
        state = await _call(
            "PUT", f"/sources/{row['id']}/settings", body={"values": settings}
        )
        done["settings"] = sorted(settings)
        done["needs_setup"] = state["needs_setup"]
    if changes:
        updated = await _call("PATCH", f"/sources/{row['id']}", body=changes)
        done.update({k: updated.get(k) for k in changes})
    if len(done) == 1:
        raise DropkeepError("Nothing to change: pass at least one field")
    return _render(done)


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, openWorldHint=True
    )
)
async def run_source(source: str, query: str | None = None) -> str:
    """Collect from one source now, in the background (an optional search query)."""
    row = await _find_source(source)
    params = {"query": query} if query else None
    return await _request("POST", f"/sources/{row['id']}/run", params=params)


# ── Products and listings ───────────────────────────────────────────────────


@mcp.tool(annotations=READ)
async def list_products(
    q: str | None = None, watched: bool = False, limit: int = 20, offset: int = 0
) -> str:
    """Tracked products, newest-updated first. watched=True limits to products with a watch."""
    return await _request(
        "GET",
        "/products",
        params=_params(q=q, watched=watched, limit=min(limit, 200), offset=offset),
    )


@mcp.tool(annotations=READ)
async def get_product(product_id: int) -> str:
    """One product with every retailer offer, best current price, and lowest/highest ever."""
    return await _request("GET", f"/products/{product_id}")


@mcp.tool(annotations=READ)
async def product_history(
    product_id: int, range: Literal["1w", "1m", "3m", "6m", "1y", "all"] = "3m"
) -> str:
    """Recorded price history of one product, per retailer."""
    return await _request(
        "GET", f"/products/{product_id}/history", params={"range": range}
    )


@mcp.tool(annotations=READ)
async def list_listings(
    q: str | None = None,
    kind: str | None = None,
    city: str | None = None,
    district: str | None = None,
    property_type: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    min_area: float | None = None,
    max_area: float | None = None,
    min_rooms: int | None = None,
    max_rooms: int | None = None,
    max_price_per_m2: float | None = None,
    sort: Literal["newest", "price_asc", "price_desc", "ppm_asc"] = "newest",
    limit: int = 20,
    offset: int = 0,
) -> str:
    """Active second-hand and real-estate listings with filters (prices EUR, area m²)."""
    return await _request(
        "GET",
        "/listings",
        params=_params(
            q=q,
            kind=kind,
            city=city,
            district=district,
            property_type=property_type,
            min_price=min_price,
            max_price=max_price,
            min_area=min_area,
            max_area=max_area,
            min_rooms=min_rooms,
            max_rooms=max_rooms,
            max_price_per_m2=max_price_per_m2,
            sort=sort,
            limit=min(limit, 200),
            offset=offset,
        ),
    )


@mcp.tool(annotations=READ)
async def get_listing(listing_id: int) -> str:
    """Full details and price history of one listing."""
    return await _request("GET", f"/listings/{listing_id}")


# ── Watches ─────────────────────────────────────────────────────────────────


@mcp.tool(annotations=READ)
async def list_watches(
    type: Literal["product", "search", "real_estate", "promotion"] | None = None,
    enabled: bool | None = None,
) -> str:
    """Watches (tracked products, saved searches, property searches, promotion alerts)."""
    params = _params(type=type)
    if enabled is not None:
        params["enabled"] = "true" if enabled else "false"
    return await _request("GET", "/watches", params=params)


@mcp.tool(annotations=READ)
async def test_watch(watch_id: int, limit: int = 10) -> str:
    """What a watch would match right now. Sends no alert."""
    return await _request(
        "POST", f"/watches/{watch_id}/test", params={"limit": max(1, min(limit, 50))}
    )


@mcp.tool(annotations=WRITE)
async def track_url(
    url: str,
    name: str | None = None,
    target_price_eur: float | None = None,
    notify_on: NotifyOn = "any_drop",
    drop_threshold_pct: float = 5.0,
    check_interval_minutes: int = 240,
) -> str:
    """Start tracking a product or listing page by URL (creates the product and a watch).

    Fails if no Dropkeep adapter supports the site.
    """
    body = {
        "url": url,
        "name": name,
        "target_price_eur": target_price_eur,
        "notify_on": notify_on,
        "drop_threshold_pct": drop_threshold_pct,
        "check_interval_minutes": check_interval_minutes,
    }
    return await _request(
        "POST", "/track-url", body={k: v for k, v in body.items() if v is not None}
    )


@mcp.tool(annotations=WRITE)
async def create_watch(
    type: Literal["product", "search", "real_estate"],
    query: str | None = None,
    product_id: int | None = None,
    name: str | None = None,
    target_price_eur: float | None = None,
    notify_on: NotifyOn = "any_drop",
    drop_threshold_pct: float = 5.0,
    source_ids: list[int] | None = None,
    criteria: dict[str, Any] | None = None,
    check_interval_minutes: int = 60,
) -> str:
    """Create a watch that alerts on price changes of products, searches or property.

    type="product" needs product_id; type="search" needs query;
    type="real_estate" takes criteria such as {"city": ..., "district": ...,
    "property_type": ..., "max_price": ..., "min_rooms": ...}.
    For store-chain offers use create_promotion_watch.
    """
    body = {
        "type": type,
        "query": query,
        "product_id": product_id,
        "name": name,
        "target_price_eur": target_price_eur,
        "notify_on": notify_on,
        "drop_threshold_pct": drop_threshold_pct,
        "source_ids": source_ids or [],
        "criteria": criteria or {},
        "check_interval_minutes": check_interval_minutes,
    }
    return await _request(
        "POST", "/watches", body={k: v for k, v in body.items() if v is not None}
    )


def _promo_criteria(
    keywords,
    exclude,
    chains,
    categories,
    min_discount,
    max_price_eur,
    hide_card_only,
    skip_suspicious,
    only_new,
) -> dict[str, Any]:
    return {
        "keywords": keywords or [],
        "exclude": exclude or [],
        "chains": chains or [],
        "categories": categories or [],
        "min_discount": min_discount,
        "max_price_eur": max_price_eur,
        "hide_card_only": hide_card_only,
        "skip_suspicious": skip_suspicious,
        "only_new": only_new,
    }


@mcp.tool(annotations=READ)
async def preview_promotion_watch(
    keywords: list[str] | None = None,
    exclude: list[str] | None = None,
    chains: list[str] | None = None,
    categories: list[Category] | None = None,
    min_discount: float | None = None,
    max_price_eur: float | None = None,
    hide_card_only: bool = False,
    skip_suspicious: bool = False,
) -> str:
    """How many current promotions a promotion watch with these filters would report.

    Run it before create_promotion_watch to check the keywords are not too broad
    or too narrow. Returns the total and a few sample offers.
    """
    criteria = _promo_criteria(
        keywords,
        exclude,
        chains,
        categories,
        min_discount,
        max_price_eur,
        hide_card_only,
        skip_suspicious,
        False,
    )
    data = await _call("POST", "/promotion-watches/preview", body=criteria)
    data["items"] = [_promotion(i) for i in data.get("items", [])]
    return _render(data)


@mcp.tool(annotations=WRITE)
async def create_promotion_watch(
    keywords: list[str] | None = None,
    exclude: list[str] | None = None,
    chains: list[str] | None = None,
    categories: list[Category] | None = None,
    min_discount: float | None = None,
    max_price_eur: float | None = None,
    hide_card_only: bool = False,
    skip_suspicious: bool = False,
    only_new: bool = True,
    schedule: Literal["daily", "weekly", "interval"] = "daily",
    times: list[str] | None = None,
    days: list[int] | None = None,
    interval_hours: float = 6,
    name: str | None = None,
) -> str:
    """Alert on store-chain promotions matching keywords, stores and filters.

    keywords match product names (any of them; Bulgarian or Latin), exclude
    drops matches. chains are store slugs (see promotion_facets).
    skip_suspicious hides offers whose "old price" history looks inflated.
    only_new reports each offer once instead of on every run.
    schedule: "daily" at `times` (HH:MM, Sofia time, default ["08:00"]);
    "weekly" at `times` on `days` (0=Mon..6=Sun); "interval" every
    `interval_hours` (at least 1).
    """
    criteria = _promo_criteria(
        keywords,
        exclude,
        chains,
        categories,
        min_discount,
        max_price_eur,
        hide_card_only,
        skip_suspicious,
        only_new,
    )
    criteria["schedule"] = {
        "mode": schedule,
        "times": times or ["08:00"],
        "days": days if days is not None else list(range(7)),
    }
    body = {
        "type": "promotion",
        "name": name,
        "criteria": criteria,
        "check_interval_minutes": max(60, min(int(interval_hours * 60), 10080)),
    }
    return await _request(
        "POST", "/watches", body={k: v for k, v in body.items() if v is not None}
    )


@mcp.tool(annotations=WRITE)
async def update_watch(
    watch_id: int,
    name: str | None = None,
    enabled: bool | None = None,
    target_price_eur: float | None = None,
    notify_on: NotifyOn | None = None,
    drop_threshold_pct: float | None = None,
    query: str | None = None,
    criteria: dict[str, Any] | None = None,
    check_interval_minutes: int | None = None,
) -> str:
    """Change a watch. Only the fields you pass change.

    criteria is merged into the watch's current criteria, so pass only the keys
    to change, e.g. {"keywords": ["кафе", "coffee"]} or {"max_price": 150000}.
    enabled=False pauses the watch without deleting it.
    """
    body: dict[str, Any] = {
        "name": name,
        "enabled": enabled,
        "target_price_eur": target_price_eur,
        "notify_on": notify_on,
        "drop_threshold_pct": drop_threshold_pct,
        "query": query,
        "check_interval_minutes": check_interval_minutes,
    }
    body = {k: v for k, v in body.items() if v is not None}
    if criteria:
        current = await _call("GET", f"/watches/{watch_id}")
        body["criteria"] = {**(current.get("criteria") or {}), **criteria}
    if not body:
        raise DropkeepError("Nothing to change: pass at least one field")
    return await _request("PATCH", f"/watches/{watch_id}", body=body)


@mcp.tool(annotations=WRITE)
async def mute_watch(watch_id: int, hours: int = 24) -> str:
    """Silence a watch's alerts for `hours` (0 unmutes). It keeps checking prices."""
    return await _request(
        "POST", f"/watches/{watch_id}/mute", params={"hours": max(0, hours)}
    )


@mcp.tool(annotations=DESTRUCTIVE)
async def delete_watch(watch_id: int) -> str:
    """Delete a watch and its alert settings permanently. Prefer update_watch(enabled=False) to pause."""
    await _call("DELETE", f"/watches/{watch_id}")
    return f"Deleted watch {watch_id}"


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, openWorldHint=True
    )
)
async def run_watch(watch_id: int) -> str:
    """Re-check one watch now (runs in the background; read results afterwards)."""
    return await _request("POST", f"/watches/{watch_id}/run")


# ── Shopping lists ──────────────────────────────────────────────────────────

ItemKind = Literal["promotion", "offer", "product", "listing", "custom"]


def _list_item(item: dict[str, Any]) -> dict[str, Any]:
    out = {
        k: v
        for k, v in item.items()
        if k not in ("image_url", "created_at", "position", "list_id")
    }
    out["image_url"] = _image(item.get("image_url"))
    return out


def _list_detail(data: dict[str, Any]) -> dict[str, Any]:
    return {
        **{k: v for k, v in data.items() if k != "items"},
        "items": [_list_item(i) for i in data.get("items", [])],
    }


async def _resolve_list(
    list_id: int | None, list_name: str | None, *, create: bool
) -> tuple[int, str, bool]:
    """(id, name, created) for a list given by id or name.

    With neither, the only list is used; with no lists, one named "Shopping
    list" is created when `create` is set.
    """
    if list_id is not None:
        data = await _call("GET", f"/shopping-lists/{list_id}")
        return data["id"], data["name"], False
    lists = await _call("GET", "/shopping-lists")
    if list_name:
        wanted = list_name.strip().casefold()
        match = next(
            (lst for lst in lists if lst["name"].strip().casefold() == wanted), None
        )
        if match:
            return match["id"], match["name"], False
        if not create:
            names = ", ".join(lst["name"] for lst in lists) or "none"
            raise DropkeepError(
                f"No shopping list named {list_name!r} (lists: {names})"
            )
        made = await _call("POST", "/shopping-lists", body={"name": list_name.strip()})
        return made["id"], made["name"], True
    if len(lists) == 1:
        return lists[0]["id"], lists[0]["name"], False
    if not lists and create:
        made = await _call("POST", "/shopping-lists", body={"name": "Shopping list"})
        return made["id"], made["name"], True
    if not lists:
        raise DropkeepError("There are no shopping lists yet")
    names = ", ".join(f"{lst['name']} (id {lst['id']})" for lst in lists)
    raise DropkeepError(
        f"Several shopping lists exist; pass list_id or list_name: {names}"
    )


@mcp.tool(annotations=READ)
async def list_shopping_lists() -> str:
    """Shopping lists with item counts, items still to buy and their total in EUR."""
    return await _request("GET", "/shopping-lists")


@mcp.tool(annotations=READ)
async def get_shopping_list(
    list_id: int | None = None, list_name: str | None = None, as_text: bool = False
) -> str:
    """One shopping list with its items, grouped by store in the app.

    Pass list_id or list_name; with neither, the only list is shown.
    Each item has title, store, price, quantity, checked (already bought),
    `available` (false = the promotion ended) and `current_price_eur` when the
    shop price has moved since it was added. as_text=True returns a plain-text
    checklist grouped by store, ready to share.
    """
    lid, _, _ = await _resolve_list(list_id, list_name, create=False)
    if as_text:
        return (await _call("GET", f"/shopping-lists/{lid}/text"))["text"]
    return _render(_list_detail(await _call("GET", f"/shopping-lists/{lid}")))


@mcp.tool(annotations=WRITE)
async def create_shopping_list(name: str) -> str:
    """Create an empty shopping list."""
    return _render(
        _list_detail(await _call("POST", "/shopping-lists", body={"name": name}))
    )


@mcp.tool(annotations=WRITE)
async def add_to_shopping_list(
    kind: ItemKind = "custom",
    ref_id: int | None = None,
    title: str | None = None,
    list_id: int | None = None,
    list_name: str | None = None,
    quantity: int = 1,
    note: str | None = None,
    store: str | None = None,
    price_eur: float | None = None,
) -> str:
    """Put something on a shopping list.

    From a tool result: kind="promotion" with the id from search_promotions,
    kind="offer" or "listing" with the id from search_stored, kind="product"
    with a product id. The store, price, unit and validity are copied from
    Dropkeep. Anything else: kind="custom" with a title (store and price
    optional), e.g. "хляб".
    The list is chosen by list_id or list_name; a new list_name is created.
    With neither, the only list is used (or "Shopping list" is created when
    there is none). Adding the same thing again raises its quantity.
    """
    lid, lname, created = await _resolve_list(list_id, list_name, create=True)
    body = {
        "kind": kind,
        "ref_id": ref_id,
        "title": title,
        "quantity": max(1, min(quantity, 999)),
        "note": note,
        "store": store,
        "price_eur": price_eur,
    }
    result = await _call(
        "POST",
        f"/shopping-lists/{lid}/items",
        body={k: v for k, v in body.items() if v is not None},
    )
    return _render(
        {
            "list": {"id": lid, "name": lname, "created": created},
            "merged_with_existing": result["merged"],
            "item": _list_item(result["item"]),
        }
    )


@mcp.tool(annotations=WRITE)
async def update_shopping_item(
    list_id: int,
    item_id: int,
    quantity: int | None = None,
    checked: bool | None = None,
    note: str | None = None,
) -> str:
    """Change an item's quantity or note, or tick it as bought (checked=True)."""
    body = {"quantity": quantity, "checked": checked, "note": note}
    body = {k: v for k, v in body.items() if v is not None}
    if not body:
        raise DropkeepError("Nothing to change: pass quantity, checked or note")
    return _render(
        _list_item(
            await _call(
                "PATCH", f"/shopping-lists/{list_id}/items/{item_id}", body=body
            )
        )
    )


@mcp.tool(annotations=DESTRUCTIVE)
async def remove_from_shopping_list(list_id: int, item_id: int) -> str:
    """Take one item off a shopping list."""
    await _call("DELETE", f"/shopping-lists/{list_id}/items/{item_id}")
    return f"Removed item {item_id} from list {list_id}"


@mcp.tool(annotations=DESTRUCTIVE)
async def clear_bought_items(list_id: int) -> str:
    """Remove every ticked (bought) item from a list; returns the remaining list."""
    return _render(
        _list_detail(await _call("POST", f"/shopping-lists/{list_id}/clear-checked"))
    )


@mcp.tool(annotations=DESTRUCTIVE)
async def delete_shopping_list(list_id: int) -> str:
    """Delete a shopping list and all its items permanently."""
    await _call("DELETE", f"/shopping-lists/{list_id}")
    return f"Deleted shopping list {list_id}"


def main() -> None:
    parser = argparse.ArgumentParser(description="Dropkeep MCP server")
    parser.add_argument(
        "--http",
        type=int,
        metavar="PORT",
        help="serve streamable HTTP on 127.0.0.1:PORT",
    )
    args = parser.parse_args()
    if args.http:
        mcp.settings.host = "127.0.0.1"
        mcp.settings.port = args.http
        mcp.run(transport="streamable-http")
    else:
        mcp.run()


if __name__ == "__main__":
    main()
