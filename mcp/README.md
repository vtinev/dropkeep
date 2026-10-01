# PriceWatch MCP server

`pricewatch_mcp.py` exposes PriceWatch to MCP clients. It is a stateless wrapper
over the REST API (needs only `mcp` and `httpx`), so it can run anywhere that
reaches the API.

| Env | Meaning |
| --- | --- |
| `PRICEWATCH_URL` | API root incl. `/api/v1`, e.g. `http://pricewatch:8000/modules/pricewatch/app/api/v1` |
| `PRICEWATCH_API_TOKEN` | the instance's `PW_API_TOKEN` |
| `PRICEWATCH_MCP_MAX_CHARS` | cap on a tool result's size (default 30000) |

Tools — read: `overview`, `deals`, `search_stored`, `search_live`, `list_sources`,
`list_products`, `get_product`, `product_history`, `list_listings`, `get_listing`,
`list_watches`, `real_estate_trend`, `real_estate_districts`; write: `track_url`,
`create_watch`, `run_watch`. Tools carry `readOnlyHint` annotations so clients
with a plan/read-only mode can tell them apart.

## Odysseus

Odysseus mounts this directory at `/opt/pricewatch-mcp` and spawns it over stdio
(Settings → MCP: command `python`, args `["/opt/pricewatch-mcp/pricewatch_mcp.py"]`,
plus the two env vars). Both stacks join the external Docker network
`pricewatch-mcp` (`docker network create pricewatch-mcp`), which is how
`http://pricewatch:8000` resolves.

## Other clients

```sh
# stdio, deps resolved by uv
PRICEWATCH_URL=http://127.0.0.1:8000/modules/pricewatch/app/api/v1 \
PRICEWATCH_API_TOKEN=... uv run mcp/pricewatch_mcp.py

# streamable HTTP on 127.0.0.1:8765 (no auth of its own — keep it local)
uv run mcp/pricewatch_mcp.py --http 8765
```
