# Backup and restore

PriceWatch keeps everything in one SQLite file, `data/pricewatch.db`. Backups are consistent copies of that file in `data/backups/`.

## Backups

- Nightly at 03:00 the housekeeping job uses SQLite's online backup API to copy the configured database, including committed WAL transactions, into a private temporary file. It checks database integrity and foreign keys before atomically publishing `data/backups/pricewatch-YYYYMMDD-HHMMSS-microseconds.db`. The newest 14 are kept; a failed backup leaves existing backups intact. There is no live-file-copy fallback.
- On demand: `cd backend && uv run pricewatch db backup`, or **Settings → Backup** in the UI (`POST /api/v1/maintenance/backup`).
- `data/` is gitignored and permission-locked (`0700`, files `0600`). Copy `data/backups/` off the machine if you want an off-site copy; each file is self-contained.

Things that are *not* in the backup: `.env` (API token, Telegram token, LLM URL), `data/webpush-private.pem` (the optional background-notification signing key), and `data/http_cache/` (disposable). Keep `.env` and the signing key somewhere safe separately. Restore the signing key to preserve existing browser subscriptions.

## Restore

1. Stop the server (`pricewatch serve` or `docker compose down`). Restoring under a running writer will corrupt the file.
2. Pick a backup: `ls -la data/backups/`.
3. Restore:

   ```bash
   cd backend
   uv run pricewatch db restore ../data/backups/pricewatch-20260818-030000-000000.db
   ```

   With Docker, run the same command in a one-off container as the application user (the data lives in the `pricewatch-data` volume or `./data`, mounted at `/app/data`):

   ```bash
   docker compose run --rm --user 10001:10001 pricewatch ls /app/data/backups
   docker compose run --rm --user 10001:10001 pricewatch \
     pricewatch db restore /app/data/backups/pricewatch-20260818-030000-000000.db --yes
   ```

   The command verifies the backup with `PRAGMA integrity_check`, saves the current database to `data/backups/pricewatch-pre-restore-<stamp>.db`, drops any stale `-wal`/`-shm` files, copies the backup into place, and prints row counts. Pass `--yes` to skip the prompt.
4. If the backup is older than the current code, nothing extra is needed: the server brings the schema forward when it starts.
5. Start the server. Scheduled scrapes are idempotent upserts, so the gap since the backup fills in over the next crawl cycle; price history between the backup and now is lost.

To undo a restore, restore the `pricewatch-pre-restore-*.db` file the command created.

## Restore drill (without touching the live database)

Point the CLI at a scratch data directory, restore there, and inspect the result:

```bash
cd backend
export PW_DATA_DIR=/tmp/pw-drill PW_DATABASE_URL=sqlite+aiosqlite:////tmp/pw-drill/pricewatch.db
uv run pricewatch db restore ../data/backups/pricewatch-20260818-030000-000000.db --yes
uv run pricewatch status
```

The regression suite also exercises a restore into a scratch SQLite database while committed transactions are still present in the source WAL, and checks that invalid copies are rejected without deleting previous backups.
