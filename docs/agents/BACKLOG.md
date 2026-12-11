# Backlog

Work an agent can pick up without asking. Take the first open task, follow the root `AGENTS.md` ("How to work a task"), and move it to Done with the commit hash in the same change. Every task ends with `scripts/check.sh` passing.

For a split, move code without changing it: same names, same bodies, same behaviour. Afterwards lower the file's number in `scripts/oversized.txt`, or delete its line once it is at 600 or under.

## Open

### S1. Move the PropertyPage helper components out of the page
- **Read:** `frontend/src/routes/PropertyPage.tsx` from line 699 to the end (`grep -n "^function\|^const .* = memo" ` to find them), `frontend/AGENTS.md`.
- **Change:** move `PropertyCollectionProgress`, `MultiSelect`, `PropertyCard`, `AuctionNote` and `ListingDetails` into `frontend/src/components/property/`, one file each, exported by name, and import them in the page. Move a type or constant along only if nothing else in the page uses it; otherwise export it from the page's new `components/property/types.ts`.
- **Done when:** `scripts/check.sh frontend` and `npm run test:e2e` pass, `PropertyPage.tsx` is about 700 lines, and its number in `scripts/oversized.txt` is lowered.

### S3. Move housekeeping out of `tasks/runner.py`
- **Read:** `backend/dropkeep/tasks/runner.py` from `housekeeping` to the end.
- **Change:** move `housekeeping`, `PROMO_KEEP_DAYS`, `ALERT_KEEP_DAYS`, `prune_promotions`, `recover_stale_runs` and `backup_database` into `backend/dropkeep/tasks/housekeeping.py`; update importers (`scheduler.py`, `cli.py`, tests). Tests replace names on the runner module (`grep -rn "setattr(runner" backend/tests`); if a moved function uses one of them, patch it on the new module instead, or the patch silently stops applying.
- **Done when:** `scripts/check.sh backend` passes and `runner.py` is under 600 lines (it is 674 now); delete its line from `scripts/oversized.txt`.

### S4. Split `frontend/src/components/WatchModal.tsx`
- **Read:** `WatchModal.tsx` and `watchParts.tsx` (it already holds some of its parts).
- **Change:** move the remaining self-contained sections (each form block that has its own props) into `watchParts.tsx` or a new `components/watch/` folder until the modal is under 600 lines.
- **Done when:** `scripts/check.sh frontend` and `npm run test:e2e` (the watch flow spec) pass; the modal's line is deleted from `scripts/oversized.txt`.

### Later
Still over the limit, not yet planned: `SearchPage.tsx`, `adapters/imotinet.py`, `promos/categorize.py`, `core/models.py`, `promos/brochure_extract.py`, `e2e/real-backend.spec.ts`. `mcp/dropkeep_mcp.py` stays one file on purpose (see `mcp/AGENTS.md`).

## Done
- Split image geometry out of `promos/brochure_extract.py` into `promos/brochure_layout.py`.
- Moved live search out of `tasks/runner.py` into `tasks/search.py` (done by the local model from a plan written from this task).
- Split listing routes out of `api/routers/catalog.py` into `api/routers/listings.py`.
