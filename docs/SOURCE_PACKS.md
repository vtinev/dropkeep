# Source packs

A source pack is a file that tells Dropkeep which stores to watch and how to read
their pages: where the search results are and which parts of a page hold the product
name, link and price. Packs contain no code, so a file someone sends you cannot run
anything on your computer.

With packs you can:

- **Install** stores: from the bundled packs or from a file someone shared.
- **Make** your own: add a store through a form, preview what it extracts, then save it.
- **Share** stores: export a pack, or only some of its stores, as a file.

New to this? [Your first store](FIRST_STORE.md) walks through all three, step by step.

## Install stores

1. Open **Sources** and check your language, notification timezone, and currency (the setup wizard asks for these on first start).
2. Choose **Install** on a bundled pack, or **Import file** (you can also drop a file
   onto the Source packs area). Files are checked before anything is installed; if a
   file has problems, Dropkeep lists them by store and field.
3. To pick only some stores, choose **Choose sources** on a bundled pack, or review an
   imported file, and tick the stores you want. Existing rules are kept unless you
   explicitly choose **Replace with these rules**. Existing enablement and schedules
   are preserved.
4. Newly added stores start switched off unless you tick **Enable newly added sources**.
   Account-dependent adapters always start switched off.

Nothing is installed automatically. A fresh installation has no stores.

Bundled packs:

- **Practice: books in GBP:** Books to Scrape, a public scraping sandbox. This is a
  working tutorial, not a purchasable merchant. A site can change or become
  unavailable at any time.
- **International marketplaces:** Amazon Germany/US and eBay adapters. These can need
  browser tooling or API credentials; availability depends on the site.

The Property and Promotions pages appear in the menu once a store of that kind is
installed.

## Make a store in the UI

Choose **Add a source**. The form asks for the store name, a stable ID, the store
address, country, currency, language and timezone, the search address, and the CSS
selectors of the product box, name, link and price. Every field has a hint, and
**Start from the demo store** fills in a working example. **Duplicate store** copies
the current rules into a new entry, for example the same shop in another country.
Explicit detail-page selectors, JSON endpoints and other options are editable under
**Advanced JSON / YAML rules**.

**Preview products** fetches one page and shows up to five extracted products. It
writes no observations, creates no watches, and sends no notifications. Test both
a search query and a product URL before enabling the store. When nothing is found,
the preview reports the page's HTTP status, how many products the product box
matched, and which fields were empty in the first one.

Give each store a stable ID and keep it unchanged when fixing its rules, so updates
replace the old rules instead of adding a second store. Importing the same file twice
does not create duplicates. Multiple countries can coexist.

## Share and manage stores

Under **Installed packs**:

- **Export** downloads the whole pack as `<pack-id>.dropkeep.json`.
- Tick stores and choose **Export selected** to download a file with only those.
- **Edit rules** reopens the pack in the editor; **Restore previous rules** undoes the
  last change; **Disable pack** switches its stores off without deleting anything.
- The bin icon removes one store; **Remove pack** removes all of them. Stores that
  already collected price history, or that a watch uses, are switched off and kept.
  Stores without history are deleted. Installing the same file again brings the kept
  stores back with their history.

In the editor, **About this pack** sets the optional details shown to people before
they install your file: maintainer, homepage and countries.

## File format reference

A pack is identified by `id`; each store in it also has a stable `id`. YAML files are
accepted on import as well as JSON. Installed definitions live in the database and
survive container rebuilds.

Optional top-level fields describe the pack for people importing it:

| Field | Meaning |
| --- | --- |
| `description` | A sentence about what the pack covers. |
| `license` | The license the rules are shared under. Defaults to `MIT`. |
| `maintainer` | Who made or maintains the pack. |
| `homepage` | An `https://` address with more information. |
| `countries` | Two-letter country codes. When empty, the stores' countries are shown. |

### HTML example

```json
{
  "schema_version": 1,
  "id": "community.example-de",
  "version": "1.0.0",
  "name": "Example German stores",
  "license": "MIT",
  "sources": [{
    "id": "example_de",
    "name": "Example Store",
    "country": "DE",
    "language": "de",
    "currency": "EUR",
    "timezone": "Europe/Berlin",
    "decimal_separator": ",",
    "base_url": "https://shop.example",
    "allowed_hosts": ["shop.example"],
    "unavailable": ["nicht verfügbar", "ausverkauft"],
    "adapter": {
      "type": "html",
      "search": {
        "url": "https://shop.example/search?q={query}&page={page}",
        "max_pages": 2
      },
      "item": ".product-card",
      "fields": {
        "title": {"selector": "h2"},
        "url": {"selector": "a", "attr": "href"},
        "price": {"selector": ".price"},
        "image": {"selector": "img", "attr": "data-src||src"}
      },
      "detail": {
        "title": {"selector": "h1"},
        "price": {"selector": ".product-price"}
      }
    }
  }]
}
```

This example is a template; `shop.example` is not a live merchant. Relative links
are resolved against the fetched page. When no explicit `external_id` is mapped,
Dropkeep hashes the canonical product URL, including its full path.

The authenticated `GET /api/v1/source-packs/schema` endpoint exposes the generated
JSON Schema. Unknown fields and incompatible schema versions are rejected. Source
packs cannot contain Python modules, shell commands, arbitrary headers, or cookies.

### JSON endpoints

Replace the `adapter` above with:

```json
{
  "type": "json",
  "search": {"url": "https://shop.example/api/products?q={query}"},
  "items": "/products",
  "fields": {
    "title": "/name",
    "url": "/url",
    "price": "/offers/0/price",
    "currency": "/offers/0/currency"
  },
  "detail": {"title": "/name", "price": "/price"}
}
```

Paths use JSON Pointer syntax, not executable expressions. An empty `items` pointer
means the response itself is an array. `detail` maps a single product endpoint;
JSON sources without detail rules can search but cannot refresh a product URL.
Current pagination supports `{page}` and `{query}` only. Cursor APIs, logins,
browser-only pages, and complex promotion PDFs require reviewed Python adapters.

### Settings a store needs

A store can ask whoever installs it for values it needs to work, such as an API
key, a cookie or a region. Declare them in `settings`, then use each one as
`{settings.<id>}` in `search.url` or in `search.headers`:

```json
{
  "id": "keyed_shop",
  "name": "Keyed shop",
  "country": "DE",
  "base_url": "https://api.shop.example",
  "settings": [
    {"id": "api_key", "label": "API key", "type": "secret", "required": true,
     "hint": "Create one under Account, API access."},
    {"id": "region", "label": "Region", "type": "choice", "options": ["eu", "us"], "default": "eu"}
  ],
  "adapter": {
    "type": "json",
    "search": {
      "url": "https://api.shop.example/{settings.region}/products?q={query}",
      "headers": {"Authorization": "Bearer {settings.api_key}"}
    },
    "items": "/products",
    "fields": {"title": "/name", "url": "/url", "price": "/price"}
  }
}
```

| Field | Meaning |
| --- | --- |
| `id` | Lowercase letters, digits and `_`, used in `{settings.<id>}`. |
| `label`, `hint`, `placeholder` | What the Sources page shows next to the field. |
| `type` | `text`, `secret`, `number` or `choice` (with `options`). |
| `required` | A store with an empty required setting shows "needs setup" and does not run. |
| `default` | Used until a value is saved. Secrets cannot have one. |

Values are entered under the store on the **Sources** page, by the MCP server's
`update_source`, or while testing in the editor. They stay in that Dropkeep's
database and never go into the pack file or an export. Secrets are write-only:
after saving, Dropkeep only reports whether one is set. Headers go only to the
store's `allowed_hosts`; `Host`, `Content-Length` and other connection headers
cannot be set. A rule that uses a setting the store does not declare is
rejected on import.

## Regional behavior and limits

Sources declare the market country, parsing currency, decimal separator, availability
phrases and timezone. Display preferences do not change these merchant facts.
Prices, chart axes, watch targets, filter inputs and alert messages all use the
currency you choose in the setup wizard or under **Sources**. Internally every price
is also kept in one base currency (EUR, the base of the European Central Bank
reference rates) so stores that charge in different currencies can be compared; API
fields ending in `_eur` hold that base amount. Conversion uses the latest available
rate, and a currency without a known rate cannot be selected. A target you set is
stored in the base currency, so its amount in your currency moves slightly as
exchange rates change.
During outages, last-known cached rates may be used. No fresh rate is invented.

The generic HTML/JSON engine produces offers or secondhand/property listings.
`kind: real_estate` or `listing_kind: real_estate` enables property listings; map
location datasets and regional selectors remain a Bulgarian-specific capability.
Promotion/brochure sources currently use bundled Python adapters. UI text is English;
locale preferences change number/date formatting, not interface translations.

Imported-rule requests are limited to public HTTP(S) hosts on standard ports.
Redirect targets are validated and DNS addresses are pinned before connecting.
There are no private-network destinations, arbitrary proxies, scripts or browser
escalation in this transport. Responses are limited to 3 MB and previews to 30 seconds.
Use the reviewed Python adapter path for integrations needing additional capabilities.

Exports allow only known schema fields. Still review files before sharing: public
store URLs and descriptions should not contain personal information or embedded
credentials. Keep authenticated merchant credentials in local environment settings.
The private configuration backup (Settings) uses version 2 to include installed
source packs before watches; version-1 watch imports remain supported.

## CLI

Run from `backend/` with `uv run`, or inside the container with
`docker compose exec dropkeep`:

```bash
dropkeep pack validate stores.json
dropkeep pack import stores.json
dropkeep pack import stores.json --replace --activate
dropkeep pack export community.example-de shared-stores.json
dropkeep pack export community.example-de one-store.json --source example_de
dropkeep doctor
```

API imports refresh the runtime immediately. A separate running worker notices CLI
imports within one minute. The default single-process deployment requires no restart.
Pack changes preserve active crawls' original adapter instances.

## Contributing a pack

Submit definitions under `backend/dropkeep/packs/bundled/`, with sanitized fixture
responses and parser tests. Record the last live check in the description or PR;
fixture tests alone do not prove a live merchant still works. Include provenance and
a license for the rules, and avoid copying unnecessary copyrighted page content.
