# Adding a source

A "source" is one site Dropkeep scrapes. Most stores need no code at all: add
them in the UI or as a [source pack](SOURCE_PACKS.md), and prefer that whenever
it is enough. This guide covers the adapters that ship inside the application,
for sites the pack format cannot describe. A built-in adapter only becomes a
store on an installation once a source pack refers to it
(`"adapter": {"type": "builtin", "name": "<slug>"}`).

## Decision order

1. **Does the site expose structured data?** Check for `application/ld+json`
   (schema.org Product/Offer), `__NEXT_DATA__`, an `/api/...` JSON endpoint the
   site's own frontend calls, an RSS feed, or `sitemap.xml`. These survive
   redesigns; CSS selectors do not. Use `tier: feed` and a Python adapter.
2. **Is it ordinary server-rendered HTML?** Write a YAML file. No code.
3. **Anything else** (auth, pagination tokens, odd encodings, JS-only) - write a
   Python adapter.

## 1. YAML adapter

Drop a file in `backend/dropkeep/adapters/declarative/<slug>.yaml`:

```yaml
slug: technomarket              # unique, [a-z0-9_]
name: Technomarket
kind: retailer                  # retailer | marketplace | aggregator | real_estate
listing_kind: null              # null -> produces offers
                                # secondhand | real_estate -> produces listings
base_url: https://www.technomarket.bg
country: BG
tier: http                      # feed | http | stealth_http | browser | hardened_browser
currency: BGN                   # currency to assume when the page omits a symbol
rate_limit_rps: 0.2             # 1 request / 5s. Do not raise without reason.
schedule_minutes: 180
cache_ttl_seconds: 3600
default_condition: new          # optional; classifieds usually want `used`

search:
  url: "https://www.technomarket.bg/search?q={query}&p={page}"
  page_start: 1
  max_pages: 5

list:                           # applied to each search-result card
  item: "li.product-card"       # the repeating container - required
  title: "h3 a"                 # required
  url: {selector: "h3 a", attr: href}
  price: ".price-value"
  image: {selector: "img", attr: "data-src||src"}
  id_pattern: "-(\\d+)\\.html"  # regex capturing the site's own id from the URL

detail:                         # optional; used to refresh one item (fetch_item)
  title: "h1"
  price: ".product-price .value"
  description: ".product-description"
  images: {selector: ".gallery img", attr: "src", multiple: true}

categories:                     # optional; crawled when a watch has no query
  - "https://www.technomarket.bg/category/laptops"
```

### Field specs

Any field is either a bare CSS selector string, or a mapping:

| Key        | Meaning |
|------------|---------|
| `selector` | CSS selector. `a \|\| b` tries each in order (first non-empty wins). |
| `attr`     | Read this attribute instead of the text. `data-src\|\|src` tries each. |
| `regex`    | Apply to the extracted value; group 1 if present, else whole match. |
| `const`    | Fixed value, ignores the DOM. |
| `default`  | Used when nothing matched. |
| `multiple` | Return a list (for `images`). |

`href`/`src`/`data-src` values are resolved to absolute URLs automatically.

### Recognised field names

Common: `title` `url` `price` `currency` `image` `images` `description`
`seller` `condition` `availability` `location` `brand` `model` `category`
`external_id`

Real estate: `city` `district` `property_type` `area_m2` `rooms` `floor`
`total_floors` `year_built` `lat` `lon`

Anything else you list is kept in the item's `attrs` JSON.

## 2. Python adapter

Create `backend/dropkeep/adapters/<slug>.py`:

```python
from collections.abc import AsyncIterator

from dropkeep.adapters.base import BaseAdapter, SourceSpec
from dropkeep.core.enums import Condition, FetchTier, ListingKind, SourceKind
from dropkeep.core.schemas import Filters, RawItem
from dropkeep.scraping import parse as P


class MySiteAdapter(BaseAdapter):
    spec = SourceSpec(
        slug="mysite",
        name="My Site",
        kind=SourceKind.MARKETPLACE,
        base_url="https://mysite.bg",
        default_tier=FetchTier.HTTP,
        rate_limit_rps=0.2,
        schedule_minutes=30,
    )
    listing_kind = ListingKind.SECONDHAND   # omit/None to produce offers

    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        result = await self.fetch(f"{self.spec.base_url}/search?q={query}")
        if not result.ok:
            return
        tree = P.parse_html(result.text)
        for node in tree.css("article.ad"):
            url = P.absolute_url(self.spec.base_url, P.select_attr(node, "a", "href"))
            if not url:
                continue
            price, currency = P.parse_price(P.select_text(node, ".price"), "BGN")
            yield RawItem(
                external_id=P.id_from_url(url),
                url=P.canonical_url(url),
                title=P.select_text(node, "h2"),
                price=price,
                currency=currency,
                condition=Condition.USED,
            )

    async def fetch_item(self, url: str) -> RawItem | None:
        ...
```

The class is discovered automatically - no registration call needed. It becomes a
store on an installation once a source pack refers to it by slug (see the top of
this guide).

### Rules

- **Yield, don't accumulate.** `search`/`crawl` are async generators so the
  pipeline can stream results to the UI as they arrive.
- **Never raise on a bad page.** Return/stop instead; the runner records the run
  as degraded and the UI flags the source.
- **Set `self.degraded = True`** when your selectors match nothing but the fetch
  succeeded. That is the signal a redesign happened.
- **`external_id` must be stable** across crawls - prefer the site's own id from
  the URL over anything derived from the title.
- **Respect `rate_limit_rps`.** The politeness gate enforces it globally, but
  don't fan out dozens of detail-page fetches inside one `search()` call.
- **Currency**: pass whatever the page shows and let the pipeline convert. Never
  convert to EUR yourself.
- **Keys and cookies are source settings, not `.env` values.** Declare them in
  `SourceSpec(settings=[SettingField(id="api_key", label="API key",
  type="secret", required=True)])` and read them with `self.setting("api_key")`.
  They appear under the store on the Sources page, the MCP server can set them,
  and a store with an empty required setting shows "needs setup" instead of
  running. Stores that share one login set the same `settings_group`.

## Testing an adapter

```bash
cd backend
uv run dropkeep adapter list
uv run dropkeep adapter test olx --query "thinkpad x1" --limit 5
uv run dropkeep adapter test emag --url https://www.emag.bg/some-product/pd/XXXX/
uv run dropkeep adapter validate            # lint all YAML adapters
```

`adapter test` prints parsed items as a table and exits non-zero if nothing
parsed, which makes it usable as a health check.

Save a fixture so the parser is covered by CI without touching the network:

```bash
uv run dropkeep adapter snapshot olx --query "thinkpad" 
# writes backend/tests/fixtures/olx_search.html
```

then add a test that parses it. Per-store tests such as `backend/tests/test_alo.py`
show the pattern; simple retailers can be added to the parametrised
`test_retailer_search_fixtures_parse_real_pages` in `backend/tests/test_pipeline.py`.

## Politeness

Dropkeep usually runs from a home internet connection. Getting that address blocked is the main operational risk,
so:

- Default rate is **1 request per 5 seconds per domain**, serialised - no
  parallel requests to the same host, ever.
- Prefer one aggregator request over ten retailer requests.
- Prefer category/sitemap crawls on a schedule over hammering search endpoints.
- Detail pages are fetched only for *watched* items, not for whole result pages.
- If a source returns 403/429 repeatedly the runner puts it in cooldown and
  tells you on Telegram. Do not "fix" that by lowering the interval.
