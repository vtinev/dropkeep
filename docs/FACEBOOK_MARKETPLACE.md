# Facebook Marketplace setup

PriceWatch exposes Facebook as two sources so watches stay correctly typed:

- `facebook_marketplace` collects secondhand products.
- `facebook_real_estate` collects Marketplace property-for-sale/rental ads.

Neither source exists on a fresh install, and no bundled pack adds them.
Facebook commonly requires a logged-in session and may challenge automated
browsers, so using either source is an explicit opt-in.

1. Sign in to `facebook.com` in a browser using the account you intend to use.
2. Open Developer Tools → Network, reload Marketplace, and inspect a request to
   `facebook.com`.
3. Copy the complete `Cookie` request header into the backend environment:

   ```dotenv
   PW_FACEBOOK_COOKIE=c_user=...; xs=...; datr=...
   ```

4. Restart PriceWatch, then add one or both sources by importing a
   [source pack](SOURCE_PACKS.md) under **Sources** whose stores use the
   built-in adapters. Save this as `facebook.pricewatch.json` and import it:

   ```json
   {
     "schema_version": 1,
     "id": "local.facebook",
     "version": "1.0.0",
     "name": "Facebook Marketplace",
     "sources": [
       {
         "id": "facebook_marketplace",
         "name": "Facebook Marketplace",
         "country": "BG",
         "language": "bg",
         "currency": "EUR",
         "timezone": "Europe/Sofia",
         "kind": "marketplace",
         "listing_kind": "secondhand",
         "base_url": "https://www.facebook.com/marketplace",
         "allowed_hosts": ["www.facebook.com"],
         "schedule_minutes": 180,
         "rate_limit_rps": 0.1,
         "adapter": { "type": "builtin", "name": "facebook_marketplace" }
       }
     ]
   }
   ```

   Product searches use `facebook_marketplace`. For Property refreshes and
   real-estate watches, add a second store with `"id"` and adapter `"name"`
   set to `facebook_real_estate`, `"kind": "real_estate"` and
   `"listing_kind": "real_estate"`.
5. Facebook has no country-wide search. Set `PW_FACEBOOK_CITIES` to the
   comma-separated Marketplace location slugs to search when a search names no
   city. The default is four Bulgarian cities (`sofia,plovdiv,varna,burgas`),
   and city names typed in searches are resolved against Bulgarian places.

The cookie is read only from the environment and is never written to the
database. Treat it like a password, never commit it, and replace it when the
Facebook sources start failing or return no results, which usually means the
session has expired. Keep the conservative
default rate limit; increasing it makes account checks more likely.
