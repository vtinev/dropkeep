# Compact PriceWatch UI implementation plan

**Kind** Software. PriceWatch is a working comparison and tracking app.

**Goal** Make it easy to compare prices, act on a listing, and return to the same task across desktop and phone.

**Approved direction** Compact comparison views, consistent controls, and fluid transitions across the whole app. This brief and the acceptance criteria below are the design specification.

**Implementation** Use the executing-plans skill for sequential work in the existing React, TypeScript, Tailwind v4 and TanStack Query frontend. Finish the shared controls before adapting individual routes.

## Design decisions

Use PriceWatch's existing blue for primary actions, its neutral surfaces for grouping, and its price-change colors alongside a sign or text label. Keep the existing type family. Use tabular figures and a common trailing edge for prices. Use 16px phone gutters, 24px tablet gutters and 32px desktop gutters. Start with 8px between related controls, 16px between groups and 24px between sections. Let long titles, translated source names and currency values wrap. Keep compact desktop controls and give closely spaced phone controls a 44px touch target.

A page reads in this order: title and primary task, relevant filters, results or current state. Place section-specific actions beside the section they affect. Use direct verbs from the current product. Reserve motion for interaction feedback: 120-180ms color, border and press transitions, immediate feedback under reduced motion. Streaming results appear as they arrive. Product photos, price charts, maps and brochure art provide the visuals.

Preserve public routes, prefixed installations, external-link behavior, source availability rules, regional formatting and all existing actions. Reuse component props, query keys, mutations, form ownership and API contracts. Work against the current tree, including the in-progress setup wizard and regional settings edits. Inspect their diffs before touching overlapping files. Use local seeded or mocked data for verification.

## 1. Establish the baseline and shared frame

**Files** `frontend/src/index.css`, `frontend/src/components/ui.tsx`, `frontend/src/components/Layout.tsx`, `frontend/src/components/CommandPalette.tsx`, `frontend/src/lib/router.tsx`.

- [ ] Capture baseline views of Search with results, a watch dialog, Settings and the phone navigation using the same fixture and viewport intended for the final comparison. Record current test failures separately.
- [ ] Apply spacing, surface, typography and interaction rules in the existing theme and primitives. Keep the existing Button, Input, Select, Badge, EmptyState and PageHeader interfaces. Give hover, focus, selected, disabled and pending states visibly different treatments in light, dark and system themes.
- [ ] Align page headers, filters and content to the same edges. Allow primary actions to wrap below titles on phones. Keep the desktop sidebar and mobile drawer. Name the menu controls, expose expanded and active states, and make closed drawer contents unreachable by Tab. Extend Link with an optional aria-current prop if needed for the active page.
- [ ] Give shared dialogs an accessible title, contained keyboard focus, a reachable close action and a scrollable body. Escape closes the active overlay and returns focus to its trigger if it still exists. Route navigation from a drawer moves focus into the destination. Check the command palette and list picker individually because they own their own interactions.
- [ ] Add targeted Playwright coverage in `frontend/e2e/compact-ui.spec.ts` for opening and closing the drawer by keyboard, invoking the palette and returning from a dialog. Assert role, accessible name, active page and actual focused element. Run from frontend: `npx playwright test e2e/compact-ui.spec.ts`.

## 2. Make discovery and comparison consistent

**Files** Under `frontend/src/routes/`: `SearchPage.tsx`, `ProductPage.tsx`, `DealsPage.tsx`, `PropertyPage.tsx`, `PromotionsPage.tsx`. Under `frontend/src/components/`: `ResultCard.tsx`, `PriceChart.tsx`, `PropertyMap.tsx`, `PropertyLocationFields.tsx`, `promotions/PromoCard.tsx`, `promotions/PromotionFilters.tsx`, `promotions/Brochures.tsx`.

- [ ] Convert the Search results grid into compact rows. At desktop width use a bounded thumbnail, flexible title and metadata, aligned price and an action group. On a phone put title and thumbnail first, then price and actions. Reserve thumbnail space for missing and loading images. Preserve store links, internal detail links, list actions, tracking and seller controls. Keep the existing ResultCard props so watch matches can reuse the presentation.
- [ ] Keep the search field and submit action together. Group optional filters directly below. Give source progress a stable position above results. Keep partial results visible if another source fails. Use matching geometry for skeletons and results. Distinguish zero stores, no matches, and a failed search.
- [ ] Use the same price and action alignment on Deals. Keep Property photographs, map and detail controls together, and retain Promotions' brochure views. On Product, lead with the item and its price, followed by history and offers. Use the existing display-currency formatters throughout.
- [ ] Test with two streamed batches, a missing image, a missing price and a long title. At 1024px compare the trailing edges of two prices within 2 CSS pixels. At 390px verify the title, price and action all fit. Verify opening and closing a tracking dialog keeps the same results, filters and scroll position. Use existing data ordering and stream cleanup.

## 3. Carry the interaction through tracking and follow-up

**Files** Under `frontend/src/routes/`: `WatchesPage.tsx`, `ListsPage.tsx`, `NotificationsPage.tsx`, `AnalyticsPage.tsx`. Under `frontend/src/components/`: `WatchModal.tsx`, `watchParts.tsx`, `PromoWatchModal.tsx`, `AddToList.tsx`, `PromoActivity.tsx`.

- [ ] Put the watch name, current status and next action in predictable positions. Align list quantities, prices and totals. Give unread alerts a text or semantic state as well as color. Use the same numeric hierarchy and price-change signs on Analytics.
- [ ] Group dialog fields in reading order and keep the save action reachable on short screens. Preserve prefilled search and property criteria when validation fails. A pending save prevents duplicate submission. Show success only after the mutation succeeds. A failed save keeps the draft open with its error visible.
- [ ] Exercise Search to watch creation, watch editing and matches, and Search to list creation and item selection. Exercise the alert inbox to Watches and the existing post-save destination for Track URL. On a phone check that opening the software keyboard leaves the list picker usable. Run `npx playwright test e2e/watch-flow.spec.ts e2e/property-locations.spec.ts e2e/compact-ui.spec.ts` and the real-backend journeys in step 5.

## 4. Bring first run and administration into the same flow

**Files** `frontend/src/App.tsx`; under `frontend/src/routes/`: `SetupWizard.tsx`, `SourcesPage.tsx`, `SettingsPage.tsx`; under `frontend/src/components/`: `GettingStarted.tsx`, `StoreKindGate.tsx`, `SourcePacks.tsx`, `InstalledPacks.tsx`, `SourceFields.tsx`, `RegionalSettings.tsx`. Inspect the section components under `frontend/src/components/settings/` and edit only local layouts the shared controls do not cover.

- [ ] Apply the same heading, field, error and primary-action placement to pairing, setup and recovery screens. Keep the current wizard steps and regional defaults. At zero stores, make the existing path to install a source clear. Follow a successful install through to navigation availability.
- [ ] In Sources and Settings, align field labels, descriptions, inputs and status feedback. Preserve the existing shared save and section-specific actions. Keep sensitive input masking, pack preview, import/export and destructive confirmations intact.
- [ ] Run `npx playwright test e2e/setup-wizard.spec.ts`. Check first run, failed pairing, failed pack import, settings save and the appearance of region-specific routes after installation. Use the real-backend settings and source-pack tests in step 5.

## 5. Verify the whole journey

- [ ] From `frontend/`, run `npm run lint`, `npm run format:check`, `npm run build`, `npm run test:unit`, `npm run test:e2e` and `npm run test:e2e:integration`. The last command checks both root and prefixed deployments.
- [ ] Review every route at desktop and phone widths, including pairing, setup, empty, pending, partial result and error states where applicable. Compare the baseline screens at 1440, 1024, 820, 768 and 390px. At 320px assert the document has no horizontal overflow. Check focus order, phone keyboard, reduced motion, dark theme, map gestures and chart legibility in a real browser.
- [ ] Use the design-taste-frontend layout and screenshot scripts against the local app. Record which authenticated or seeded state each capture reached. Report checker findings in the context of a working app, including any marketing-page checks that do not apply. Keep temporary screenshots and checker output outside the shipped app.
- [ ] Review the final diff against the starting tree. Report changed workflows, actual test results, visual evidence and anything unverified.

**Completion criterion** A user can pair, finish setup, install a store, compare results, track an item, inspect an alert and manage a list with consistent controls and feedback on desktop and phone. Each data-dependent step must be demonstrated with the matching fixture or integration flow.
