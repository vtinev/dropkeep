# MCP server guide

`dropkeep_mcp.py` is one file on purpose: people run it with `uv run mcp/dropkeep_mcp.py`, and its dependencies are declared inline at the top (PEP 723). Keep it a single file with no imports from `backend/`. It is over the 600-line limit and listed in `scripts/oversized.txt`, so do not read it whole.

## Finding your way

- `grep -n "^async def \|^def " mcp/dropkeep_mcp.py` lists every tool and helper with its line. Each tool is an `async def` under `@mcp.tool(...)`, 10 to 50 lines, and is one or two calls to the REST API.
- The tools are grouped in this order: overview and real estate, promotions, stored and live search, sources, products and listings, watches, shopping lists.
- Shared helpers sit near the top: `_call` and `_request` (authenticated HTTP), `_params` (drops `None` values), `_render` (JSON, capped at `MAX_CHARS`), `_image`.
- The user-facing tool list is in `mcp/README.md`; update it when you add, rename or remove a tool.

## Adding or changing a tool

- Annotate it `READ`, `WRITE` or `DESTRUCTIVE` (or an inline `ToolAnnotations` for live web access). Deleting anything is `DESTRUCTIVE`.
- The docstring is what the calling model reads to choose the tool: say what it returns and when to use it, in one or two sentences.
- Return `_request(...)` or `_render(...)` output, never raw API errors with tokens in them.

## Tests

- `scripts/check.sh mcp` runs `test_dropkeep_mcp.py` against a fake API, no network.
- Use the `api` fixture: `fake = api({("GET", "/promotions"): (200, {...})})`, call the tool with `run(pw.tool_name(...))`, then assert on `fake.last("GET", "/promotions")` (the request that was sent) and on the returned JSON.
- A new tool gets one test for the request it sends and one for how it shapes the answer.
