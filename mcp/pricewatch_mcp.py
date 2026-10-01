# /// script
# requires-python = ">=3.10"
# dependencies = ["mcp>=1.9", "httpx>=0.27"]
# ///
"""PriceWatch MCP server.

A thin MCP front for the PriceWatch REST API, so an assistant can ask what is
tracked, look up prices and history, search sources live, and add watches.
It holds no state and imports nothing from the backend; every tool is one
authenticated HTTP call, so it runs anywhere that can reach the API.

Configuration (environment):
    PRICEWATCH_URL        API root up to and including /api/v1,
                          e.g. http://pricewatch:8000/modules/pricewatch/app/api/v1
    PRICEWATCH_API_TOKEN  the PW_API_TOKEN of that instance

Run:
    python pricewatch_mcp.py                 # stdio (default)
    python pricewatch_mcp.py --http 8765     # streamable HTTP on 127.0.0.1
    uv run pricewatch_mcp.py                 # stdio, deps resolved by uv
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

API_URL = os.environ.get(
    "PRICEWATCH_URL", "http://127.0.0.1:8000/modules/pricewatch/app/api/v1"
).rstrip("/")
API_TOKEN = os.environ.get("PRICEWATCH_API_TOKEN", "")
# Tool output goes straight into a model's context; cap it rather than let one
# broad query crowd out the conversation.
MAX_CHARS = int(os.environ.get("PRICEWATCH_MCP_MAX_CHARS", "30000"))

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)

# stderr is the MCP host's log; keep it to warnings, not one line per request.
logging.getLogger("httpx").setLevel(logging.WARNING)

mcp = FastMCP(
    "pricewatch",
    log_level="WARNING",
    instructions=(
        "PriceWatch tracks product prices across Bulgarian and EU retailers, "
        "second-hand listings, and Bulgarian real estate. Prices are in EUR. "
        "Prefer the stored-data tools (search_stored, list_products, deals) and "
        "use search_live only when fresh results from the sites are needed."
    ),
)


class PriceWatchError(RuntimeError):
    pass


def _client(timeout: float | httpx.Timeout = 30.0) -> httpx.AsyncClient:
    if not API_TOKEN:
        raise PriceWatchError("PRICEWATCH_API_TOKEN is not set for the MCP server")
    return httpx.AsyncClient(
        base_url=API_URL,
        headers={"Authorization": f"Bearer {API_TOKEN}"},
        timeout=timeout,
    )


def _params(**kwargs: Any) -> dict[str, Any]:
    out = {}
    for key, value in kwargs.items():
        if value is None or value == "" or value is False:
            continue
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
        text = text[:MAX_CHARS] + f"... [truncated at {MAX_CHARS} chars; narrow the query or lower limit]"
    return text


async def _request(method: str, path: str, *, params=None, body=None) -> str:
    async with _client() as client:
        try:
            resp = await client.request(method, path, params=params, json=body)
        except httpx.HTTPError as exc:
            raise PriceWatchError(f"PriceWatch is unreachable at {API_URL}: {exc}") from exc
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail", resp.text)
        except ValueError:
            detail = resp.text
        raise PriceWatchError(f"PriceWatch returned {resp.status_code}: {detail}")
    if resp.status_code == 204 or not resp.content:
        return "ok"
    return _render(resp.json())


# ── Overview and analytics ──────────────────────────────────────────────────


@mcp.tool(annotations=READ)
async def overview() -> str:
    """Summary of what PriceWatch tracks and how prices moved recently."""
    return await _request("GET", "/analytics/overview")


@mcp.tool(annotations=READ)
async def deals(hours: int = 24, limit: int = 10) -> str:
    """Tracked items whose price dropped in the last `hours`, best deal first."""
    return await _request("GET", "/analytics/deals", params=_params(hours=hours, limit=min(limit, 50)))


@mcp.tool(annotations=READ)
async def real_estate_trend(
    city: str | None = None,
    district: str | None = None,
    property_type: str | None = None,
    rooms: int | None = None,
    range: Literal["1m", "3m", "6m", "1y", "all"] = "1y",
    granularity: Literal["day", "week", "month"] = "month",
) -> str:
    """Bulgarian property price trend (EUR and EUR/m²) over time, optionally filtered."""
    return await _request(
        "GET",
        "/analytics/real-estate/trend",
        params=_params(
            city=city, district=district, property_type=property_type,
            rooms=rooms, range=range, granularity=granularity,
        ),
    )


@mcp.tool(annotations=READ)
async def real_estate_districts(city: str | None = None) -> str:
    """Per-district property price summary (listing counts, median EUR/m²) for a city."""
    return await _request("GET", "/analytics/real-estate/districts", params=_params(city=city))


# ── Search ──────────────────────────────────────────────────────────────────


@mcp.tool(annotations=READ)
async def search_stored(
    q: str,
    kind: Literal["offer", "listing"] | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    limit: int = 20,
) -> str:
    """Search everything PriceWatch has already collected (instant, no scraping).

    kind: "offer" for retail products, "listing" for second-hand/property listings.
    Prices are EUR.
    """
    return await _request(
        "GET",
        "/search/stored",
        params=_params(q=q, kind=kind, min_price=min_price, max_price=max_price, limit=min(limit, 100)),
    )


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
        q=q, sources=sources, min_price=min_price, max_price=max_price,
        condition=condition, kind=kind, limit=min(limit, 40),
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
                    raise PriceWatchError(f"PriceWatch returned {resp.status_code}: {resp.text}")
                async for line in resp.aiter_lines():
                    if line.startswith("event:"):
                        event = line[6:].strip()
                    elif line.startswith("data:") and event == "results":
                        payload = json.loads(line[5:].strip())
                        per_source[payload["source"]] = (
                            {"error": payload["error"]} if payload.get("error")
                            else payload.get("results", [])
                        )
                    elif line.startswith("data:") and event == "done":
                        finished = True
                        break
                    if time.monotonic() > deadline:
                        break
        except httpx.HTTPError as exc:
            if not per_source:
                raise PriceWatchError(f"Live search failed: {exc}") from exc
    results = [r for v in per_source.values() if isinstance(v, list) for r in v]
    results.sort(key=lambda r: (r.get("price_eur") is None, r.get("price_eur") or 0))
    for r in results:
        r.pop("image_url", None)
    return _render({
        "complete": finished,
        "sources_answered": sorted(per_source),
        "errors": {k: v["error"] for k, v in per_source.items() if isinstance(v, dict)},
        "results": results[: max(1, limit)],
    })


@mcp.tool(annotations=READ)
async def list_sources() -> str:
    """The retailer/listing sources PriceWatch can search, with slugs and enabled state."""
    return await _request("GET", "/sources")


# ── Products and listings ───────────────────────────────────────────────────


@mcp.tool(annotations=READ)
async def list_products(q: str | None = None, watched: bool = False, limit: int = 20, offset: int = 0) -> str:
    """Tracked products, newest-updated first. watched=True limits to products with a watch."""
    return await _request(
        "GET", "/products", params=_params(q=q, watched=watched, limit=min(limit, 200), offset=offset)
    )


@mcp.tool(annotations=READ)
async def get_product(product_id: int) -> str:
    """One product with every retailer offer, best current price, and lowest/highest ever."""
    return await _request("GET", f"/products/{product_id}")


@mcp.tool(annotations=READ)
async def product_history(product_id: int, range: Literal["1w", "1m", "3m", "6m", "1y", "all"] = "3m") -> str:
    """Recorded price history of one product, per retailer."""
    return await _request("GET", f"/products/{product_id}/history", params={"range": range})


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
            q=q, kind=kind, city=city, district=district, property_type=property_type,
            min_price=min_price, max_price=max_price, min_area=min_area, max_area=max_area,
            min_rooms=min_rooms, max_rooms=max_rooms, max_price_per_m2=max_price_per_m2,
            sort=sort, limit=min(limit, 200), offset=offset,
        ),
    )


@mcp.tool(annotations=READ)
async def get_listing(listing_id: int) -> str:
    """Full details and price history of one listing."""
    return await _request("GET", f"/listings/{listing_id}")


# ── Watches ─────────────────────────────────────────────────────────────────


@mcp.tool(annotations=READ)
async def list_watches(
    type: Literal["product", "search", "real_estate"] | None = None, enabled: bool | None = None
) -> str:
    """Watches (tracked products, saved searches, property searches) and their alert settings."""
    params = _params(type=type)
    if enabled is not None:
        params["enabled"] = "true" if enabled else "false"
    return await _request("GET", "/watches", params=params)


@mcp.tool(annotations=WRITE)
async def track_url(
    url: str,
    name: str | None = None,
    target_price_eur: float | None = None,
    notify_on: Literal["any_drop", "below_target", "restock"] = "any_drop",
    drop_threshold_pct: float = 5.0,
    check_interval_minutes: int = 240,
) -> str:
    """Start tracking a product or listing page by URL (creates the product and a watch).

    Fails if no PriceWatch adapter supports the site.
    """
    body = {
        "url": url, "name": name, "target_price_eur": target_price_eur, "notify_on": notify_on,
        "drop_threshold_pct": drop_threshold_pct, "check_interval_minutes": check_interval_minutes,
    }
    return await _request("POST", "/track-url", body={k: v for k, v in body.items() if v is not None})


@mcp.tool(annotations=WRITE)
async def create_watch(
    type: Literal["product", "search", "real_estate"],
    query: str | None = None,
    product_id: int | None = None,
    name: str | None = None,
    target_price_eur: float | None = None,
    notify_on: Literal["any_drop", "below_target", "restock"] = "any_drop",
    drop_threshold_pct: float = 5.0,
    source_ids: list[int] | None = None,
    criteria: dict[str, Any] | None = None,
    check_interval_minutes: int = 60,
) -> str:
    """Create a watch that alerts on price changes.

    type="product" needs product_id; type="search" needs query;
    type="real_estate" takes criteria such as {"city": ..., "district": ...,
    "property_type": ..., "max_price": ..., "min_rooms": ...}.
    """
    body = {
        "type": type, "query": query, "product_id": product_id, "name": name,
        "target_price_eur": target_price_eur, "notify_on": notify_on,
        "drop_threshold_pct": drop_threshold_pct, "source_ids": source_ids or [],
        "criteria": criteria or {}, "check_interval_minutes": check_interval_minutes,
    }
    return await _request("POST", "/watches", body={k: v for k, v in body.items() if v is not None})


@mcp.tool(annotations=WRITE)
async def run_watch(watch_id: int) -> str:
    """Re-check one watch now (runs in the background; read results afterwards)."""
    return await _request("POST", f"/watches/{watch_id}/run")


def main() -> None:
    parser = argparse.ArgumentParser(description="PriceWatch MCP server")
    parser.add_argument("--http", type=int, metavar="PORT", help="serve streamable HTTP on 127.0.0.1:PORT")
    args = parser.parse_args()
    if args.http:
        mcp.settings.host = "127.0.0.1"
        mcp.settings.port = args.http
        mcp.run(transport="streamable-http")
    else:
        mcp.run()


if __name__ == "__main__":
    main()
