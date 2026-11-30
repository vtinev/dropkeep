# Facebook Marketplace setup

PriceWatch exposes Facebook as two sources so watches stay correctly typed:

- `facebook_marketplace` collects secondhand products.
- `facebook_real_estate` collects Marketplace property-for-sale/rental ads.

Both sources are disabled by default. Facebook commonly requires a logged-in
session and may challenge automated browsers, so enabling either source is an
explicit opt-in.

1. Sign in to `facebook.com` in a browser using the account you intend to use.
2. Open Developer Tools → Network, reload Marketplace, and inspect a request to
   `facebook.com`.
3. Copy the complete `Cookie` request header into the backend environment:

   ```dotenv
   PW_FACEBOOK_COOKIE=c_user=...; xs=...; datr=...
   ```

4. Restart PriceWatch, open **Sources**, and enable one or both Facebook
   sources. Product searches use the first source; Property refreshes and
   real-estate watches use the second.

The cookie is read only from the environment and is never written to the
database. Treat it like a password, never commit it, and replace it when the
Sources page reports that the session may have expired. Keep the conservative
default rate limit; increasing it makes account checks more likely.
