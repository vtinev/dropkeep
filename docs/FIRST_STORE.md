# Your first store

PriceWatch starts with no stores. This guide adds one through the Sources page, checks
that it works, tracks a product, and shares the store as a file. You do not need to
write code. If PriceWatch is not running yet, start with [Installing](INSTALL.md).

The guide uses the demo store first, Books to Scrape, a public website made for
practising exactly this. Then it shows how to do the same for a real shop.

## 1. Set your region

If you went through the setup wizard on first start, this is already done. Otherwise
open **Sources**. Under **Your region and display preferences**, check the language
and number format (for example `de-DE`), the timezone your alerts should use (for
example `Europe/Berlin`), and the currency prices should be shown and entered in.
Choose **Save preferences**.

## 2. Add the demo store

1. Under **Source packs**, choose **Add a source**. An editor opens.
2. Choose **Start from the demo store**. The form fills with working rules.
3. Read the fields and their hints. Each one says what it is and where to find it.
   Fields marked * are required.

## 3. Check that it works

Under **Test extraction before saving**, choose **Preview products**. After a few
seconds you see up to five books with prices. Nothing is saved yet and no alerts
are sent.

If the preview finds nothing, it lists what it saw: whether the page loaded, how many
products the product box matched, and which fields came back empty. Fix the field it
points to and preview again.

## 4. Install it

1. Choose **Validate and review import**. PriceWatch checks the rules and lists the
   stores it will add.
2. Tick **Enable newly added sources** so the store is searched straight away.
3. Choose **Install selected sources**.

The store now appears under **Installed packs** and in the list of sources below.

## 5. Track something

Go to **Search** and search for a word from one of the book titles in the preview.
On a result, choose **Track search**: PriceWatch then checks that search on a schedule
and alerts you about new matches and price changes. To follow one exact product
instead, choose **Track URL** at the top of the Search page and paste the product's
address.

Alerts appear in the **Alert inbox**. Telegram and browser notifications can be set
up under **Settings**.

## Doing the same for a real shop

1. Choose **Add a source**, then fill in the store name, a store ID such as `my_shop`,
   the shop's address and its two-letter country code.
2. **Search address**: search the shop for anything, copy the address from your
   browser, and replace your search words with `{query}`. If the address contains a
   page number, replace it with `{page}`.
3. **Product box**: on the shop's search results, right-click a product and choose
   Inspect. Find the element that surrounds one whole product and copy its CSS
   selector, for example `.product-card`.
4. **Product name**, **Product link** and **Price**: the selectors of those parts
   inside one product box, for example `h2`, `a` and `.price`.
5. Preview, adjust until the products look right, then install as above.

To add the same shop in another country, choose **Duplicate store**, give the copy a
new ID and name, and change its address and country.

Some shops cannot be added this way: those that need a login, only work in a full
browser, or publish offers as brochure PDFs. They need a Python adapter written by a
developer; see [Adding a source](ADDING_A_SOURCE.md).

## Sharing your stores

Under **Installed packs**:

- **Export** downloads the whole pack as a `.pricewatch.json` file.
- Tick some stores and choose **Export selected** to share only those.

Before sharing, you can fill in **About this pack** in the editor (your name, a
homepage and the countries it covers). People see these details before they install
your file.

To use a file someone sent you, choose **Import file** or drop the file onto the
Source packs area, review the stores it contains, and install the ones you want.
Files contain only store addresses and extraction rules; they cannot run code.

## Removing a store

Use the bin icon next to a store, or **Remove pack** for a whole pack. Stores that
already collected price history are switched off and kept, so your watches and charts
stay intact. Stores without history are deleted.

## Editing the file by hand

Everything above edits a JSON document, which you can also change directly under
**Advanced JSON / YAML rules**. The format is described in
[Source packs](SOURCE_PACKS.md#file-format-reference). A minimal store looks like this:

```json
{
  "schema_version": 1,
  "id": "community.my-shops",
  "name": "My shops",
  "sources": [
    {
      "id": "my_shop",
      "name": "My Shop",
      "country": "DE",
      "currency": "EUR",
      "base_url": "https://shop.example",
      "adapter": {
        "type": "html",
        "search": { "url": "https://shop.example/search?q={query}" },
        "item": ".product-card",
        "fields": {
          "title": { "selector": "h2" },
          "url": { "selector": "a", "attr": "href" },
          "price": { "selector": ".price" }
        }
      }
    }
  ]
}
```
