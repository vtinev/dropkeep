# Frontend guide

React 19, TypeScript strict, Vite, Tailwind CSS v4, TanStack React Query. Run everything from `frontend/` with `npm run ...`. Repo-wide rules are in the root `AGENTS.md`.

## Map of `src/`

- `App.tsx`: layout, lazy-loaded pages and which path shows which page. Add a page here.
- `routes/`: one file per page (`SearchPage`, `PropertyPage`, `PromotionsPage`, `WatchesPage`, `SourcesPage`, `SettingsPage`, `SetupWizard`...).
- `components/`: shared pieces. `ui.tsx` holds the small building blocks (buttons, cards, inputs); reuse them before writing new ones. `promotions/` and `settings/` hold the parts of those two pages.
- `lib/api.ts`: the only place that calls the backend: `request()` plus the `api` object with one method per endpoint.
- `lib/apiTypes.ts`: types of what the API returns. Keep them in step with the backend's Pydantic schemas (`backend/dropkeep/core/schemas.py`).
- `lib/router.tsx`, `lib/paths.ts`: the app's own small router (`useRouter`, `navigate`) and base-path handling for reverse proxies.
- the rest of `lib/`: formatting, hooks, PWA and push helpers.

## TypeScript rules

- Strict mode; no `any`. Type API data with `lib/apiTypes.ts`.
- Fetch through `api` in `lib/api.ts` inside `useQuery` / `useMutation`; never call `fetch` from a component.
- Lint with oxlint (`npm run lint`), format with Prettier (`npm run format:check`; no semicolons, single quotes, `printWidth: 110`). `npm run format` fixes formatting.
- Keep pages small: move a card, filter bar or modal section into `components/` when a page grows. `PropertyPage.tsx`, `WatchModal.tsx` and `SearchPage.tsx` are already over the limit; do not add to them.
- No country-specific UI unless a matching store is installed (root invariant).

## Checks and tests

- `scripts/check.sh frontend` (from the repo root) runs lint, format check, build (which type-checks) and unit tests.
- Unit tests: `tests/*.test.mjs`, run with `node --test`.
- Browser tests (Playwright) live in `e2e/`. Run `npm run test:e2e` and `npm run test:e2e:integration` after changing a user flow.
