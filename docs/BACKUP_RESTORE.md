# Backup and restore

PriceWatch keeps everything in one SQLite file, `data/pricewatch.db`. Backups are consistent copies of that file in `data/backups/`.

## Backups

- Nightly at 03:00 the housekeeping job runs `VACUUM INTO data/backups/pricewatch-YYYYMMDD-HHMMSS.db` (falls back to a file copy if that fails). The newest 14 are kept.
- On demand: `cd backend && uv run pricewatch db backup`, or **Settings → Back up now** in the UI (`POST /api/v1/maintenance/backup`).
- `data/` is gitignored and permission-locked (`0700`, files `0600`). Copy `data/backups/` off the machine if you want an off-site copy; each file is self-contained.

Things that are *not* in the backup: `.env` (API token, Telegram token, LLM URL) and `data/http_cache/` (disposable). Keep `.env` somewhere safe separately.

## Restore

1. Stop the server (`pricewatch serve` or `docker compose down`). Restoring under a running writer will corrupt the file.
2. Pick a backup: `ls -la data/backups/`.
3. Restore:

   ```bash
   cd backend
   uv run pricewatch db restore ../data/backups/pricewatch-20260818-030000.db
   ```

   The command verifies the backup with `PRAGMA integrity_check`, saves the current database to `data/backups/pricewatch-pre-restore-<stamp>.db`, drops any stale `-wal`/`-shm` files, copies the backup into place, and prints row counts. Pass `--yes` to skip the prompt.
4. If the backup is older than the current code, bring the schema forward: `uv run alembic upgrade head`.
5. Start the server. Scheduled scrapes are idempotent upserts, so the gap since the backup fills in over the next crawl cycle; price history between the backup and now is lost.

To undo a restore, restore the `pricewatch-pre-restore-*.db` file the command created.

## Restore drill (without touching the live database)

Point the CLI at a scratch data directory, restore there, and inspect the result:

```bash
cd backend
export PW_DATA_DIR=/tmp/pw-drill PW_DATABASE_URL=sqlite+aiosqlite:////tmp/pw-drill/pricewatch.db
uv run pricewatch db restore ../data/backups/pricewatch-20260818-030000.db --yes
uv run pricewatch status
```

Last verified: 2026-09-12, restoring `pricewatch-20260818-030000.db` into a scratch directory and reading it back with `pricewatch status`.
