# Alerts, location enrichment, and portable configuration

## Alert inbox

Open **Alert inbox** to inspect matching watch rules, old/new prices, delivery attempts, and failures. New alerts retain the rule and watch name as they were when the event was queued. Older alerts may not contain that snapshot.

The delivery-state filter applies to Telegram. Browser deliveries appear underneath each alert and have independent states. **Retry delivery** requeues a failed Telegram message; **Retry browser alert** requeues that browser's failed delivery. The scheduler processes each queue every minute, respects quiet hours and muted/disabled watches, and stops after five failed attempts. Browser retries use increasing delays. Expired browser subscriptions are removed automatically; enable background alerts again in that browser to resubscribe.

## Browser alerts with the tab closed

The default browser-notification option polls while PriceWatch is open. The separate **Background browser alerts** option uses encrypted Web Push and does not depend on an open tab. It requires HTTPS (localhost also works), a supported browser, and the server add-on. Browser/OS notification settings can still affect delivery.

For Docker, add these values to `.env`, using your contact address:

```dotenv
PW_INSTALL_WEB_PUSH=true
PW_WEB_PUSH_ENABLED=true
PW_WEB_PUSH_SUBJECT=mailto:owner@example.com
```

The add-on is a build option, so this needs an image built from a clone of the repository: rebuild with `docker compose up --build -d`. The published image used by the one-file install does not include it. For a native install:

```bash
cd backend
uv pip install -r requirements-webpush.txt
```

Set `PW_WEB_PUSH_ENABLED=true` and `PW_WEB_PUSH_SUBJECT` before restarting the server. Then open **Settings → Background browser alerts → Enable background** on each browser. The app generates a persistent VAPID key in `data/webpush-private.pem` with private file permissions. Preserve that file alongside `.env` when moving/restoring the server; losing it requires browser resubscription. No credentials are embedded in the service worker.

The core application installs from `uv.lock`. The optional transport is installed separately from `requirements-webpush.txt`, which pins pywebpush; its transitive dependencies are resolved at installation. See the [pywebpush documentation](https://github.com/web-push-libs/pywebpush) and [browser subscription API](https://developer.mozilla.org/en-US/docs/Web/API/PushManager/subscribe).

## Move watches and preferences

Use **Settings → Move watches & preferences → Export configuration** to download JSON. It includes:

- Watches and their criteria, source slugs, enabled state, and product links.
- Digest/quiet-hour settings, drop threshold, and non-secret model preferences.
- This browser's theme preference.

It excludes API/bot credentials, browser subscriptions, and price history. Keep using database backups to preserve history. Custom sources must be registered on the destination before importing.

**Import configuration** adds watches and skips identical ones. It does not overwrite existing watches or send historical-match alerts. Product/source IDs are remapped on the destination. Imported product links show an unknown price until their next scheduled check; previously collected prices are not fabricated. Theme changes apply immediately in the importing browser.

Product and property detail panels also offer **Export CSV** for all recorded price observations. Blank values remain blank, including unknown shipping. Source names that could become spreadsheet formulas are escaped.

## Observed property analytics

Property trends use actual price observations. Each listing contributes its last observation within each day/week/month, so frequently scraped listings do not gain extra weight. Segment filters use current listing attributes. Historical €/m² uses the area recorded with each observation; older observations without area snapshots remain available for price trends but do not invent historical €/m².

Deal comparisons stay within the same city, property type, and (when known) district/room count. At least five comparable listings are required, and the Deals page displays the sample size.
