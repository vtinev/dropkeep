# PriceWatch MCP server

`pricewatch_mcp.py` exposes PriceWatch to MCP clients. It is a stateless wrapper
over the REST API (needs only `mcp` 1.x and `httpx`), so it can run anywhere that
reaches the API.

| Env | Meaning |
| --- | --- |
| `PRICEWATCH_URL` | API root incl. `/api/v1`, e.g. `http://pricewatch:8000/api/v1` |
| `PRICEWATCH_API_TOKEN` | the instance's API token: `PW_API_TOKEN` if you set one, otherwise the generated token in the data folder (`docker compose exec pricewatch cat /app/data/api-token`) |
| `PRICEWATCH_PUBLIC_URL` | optional public origin of the web app; turns the relative image links of brochure items into absolute ones (they are dropped without it) |
| `PRICEWATCH_MCP_MAX_CHARS` | cap on a tool result's size (default 30000) |

Tools:

| Group | Read | Write |
| --- | --- | --- |
| Promotions | `search_promotions`, `promotion_facets`, `list_brochures`, `preview_promotion_watch` | `create_promotion_watch` |
| Search | `search_stored` (offers, listings and top promotions), `search_live`, `list_sources` | |
| Products and listings | `list_products`, `get_product`, `product_history`, `list_listings`, `get_listing`, `deals` | `track_url` |
| Analytics | `overview`, `real_estate_trend`, `real_estate_districts` | |
| Watches | `list_watches`, `test_watch` | `create_watch`, `update_watch`, `mute_watch`, `run_watch`, `delete_watch` (destructive) |
| Shopping lists | `list_shopping_lists`, `get_shopping_list` (also as plain text) | `create_shopping_list`, `add_to_shopping_list`, `update_shopping_item`, `remove_from_shopping_list`, `clear_bought_items`, `delete_shopping_list` (the last three destructive) |

Tools carry `readOnlyHint` / `destructiveHint` annotations so clients with a
plan or read-only mode can tell them apart.

## Running in Docker next to PriceWatch

Join both containers to the external `pricewatch-mcp` network
(`docker network create pricewatch-mcp`) so the MCP server can resolve
`http://pricewatch:8000`. Restart your MCP client after changing the configuration.

## Other clients

```sh
# stdio, deps resolved by uv
PRICEWATCH_URL=http://127.0.0.1:18010/api/v1 \
PRICEWATCH_API_TOKEN=... uv run mcp/pricewatch_mcp.py

# streamable HTTP on 127.0.0.1:8765 (no auth of its own - keep it local)
uv run mcp/pricewatch_mcp.py --http 8765
```

## Tests

The folder shares its name with the SDK package, so run the tests from inside
it with `-P` (no current directory on `sys.path`):

```sh
cd mcp
uv run --no-project --with "mcp>=1.9,<2" --with httpx --with pytest \
  python -P -m pytest -p no:cacheprovider --rootdir=. .
```
