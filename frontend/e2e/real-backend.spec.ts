import { readFileSync, writeFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'

const prefix = process.env.E2E_PREFIX || ''
const token = { Authorization: 'Bearer e2e-token' }

test('search, track, price drop, delivery, export and prefixed navigation', async ({ page, request }) => {
  await page.goto(`${prefix}/`)
  await page.getByLabel('API token').fill('e2e-token')
  await page.getByRole('button', { name: 'Connect', exact: true }).click()
  await page
    .getByRole('textbox', { name: /search/i })
    .first()
    .fill('ThinkPad T14')
  await page.getByRole('button', { name: 'Search', exact: true }).click()
  await expect(page.getByRole('link', { name: 'ThinkPad T14', exact: true }).first()).toBeVisible()
  await expect(page).toHaveURL(new RegExp(`${prefix}/\\?q=`))
  await page.getByRole('button', { name: 'Track URL', exact: true }).click()
  await page.getByLabel(/URL/i).last().fill('https://fixture.example/laptop')
  await page.getByRole('button', { name: 'Inspect and track' }).click()
  await expect(page).toHaveURL(new RegExp(`${prefix}/product/`))
  const drop = await request.post(`${prefix}/_test/price-drop`, { headers: token })
  expect(drop.ok()).toBeTruthy()
  const sent = await request.post(`${prefix}/api/v1/notifications/flush`, { headers: token })
  expect((await sent.json()).sent).toBe(1)
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Export CSV' }).click()
  expect((await download).suggestedFilename()).toMatch(/history.csv$/)
  await page.getByRole('link', { name: 'Alert inbox' }).click()
  await expect(page.getByText('20% drop', { exact: true })).toBeVisible()
  await expect(page.getByRole('article').getByText('sent', { exact: true })).toBeVisible()
  await expect(page).toHaveURL(`${prefix}/notifications`)
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Alert inbox' })).toBeVisible()
  const manifest = await request.get(`${prefix}/manifest.webmanifest`)
  expect((await manifest.json()).scope).toBe('./')
  await page.evaluate(async () => {
    await caches.open('sibling-app').then((cache) => cache.put('/sibling-proof', new Response('keep')))
    await navigator.serviceWorker.ready
  })
  expect(await page.evaluate(() => caches.has('sibling-app'))).toBe(true)
})

test('add a search result to a new shopping list, then tick and total it', async ({ page }) => {
  await page.goto(`${prefix}/`)
  await page.getByLabel('API token').fill('e2e-token')
  await page.getByRole('button', { name: 'Connect', exact: true }).click()
  await page
    .getByRole('textbox', { name: /search/i })
    .first()
    .fill('ThinkPad T14')
  await page.getByRole('button', { name: 'Search', exact: true }).click()
  await page.getByRole('button', { name: 'Add to shopping list' }).first().click()
  await page.getByLabel('New list name').last().fill('Office')
  await page.getByRole('button', { name: 'Create list and add' }).click()
  await expect(page.getByText('Added to new list Office')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('button', { name: 'On a shopping list' }).first()).toBeVisible()

  // Adding again from the open menu removes it; add it back to keep one line.
  await page.getByRole('button', { name: 'On a shopping list' }).first().click()
  await page.getByRole('menuitemcheckbox', { name: /Office/ }).click()
  await expect(page.getByText('Removed from Office')).toBeVisible()
  await page.getByRole('menuitemcheckbox', { name: /Office/ }).click()
  await expect(page.getByText('Added to Office')).toBeVisible()
  await page.keyboard.press('Escape')

  await page.getByRole('link', { name: 'Shopping lists' }).click()
  await expect(page).toHaveURL(new RegExp(`${prefix}/lists`))
  await expect(page.getByRole('heading', { name: 'Office' })).toBeVisible()
  const list = page.getByRole('region', { name: 'Fixture shop' })
  await expect(list.getByText('ThinkPad T14')).toBeVisible()
  await page.getByRole('button', { name: 'More ThinkPad T14' }).click()
  await expect(list.getByLabel('Quantity')).toHaveText('2')
  await expect(page.locator('footer strong')).toHaveText(/2[\s .,]?000/)

  await page.getByLabel('Add an item by name').fill('Мишка')
  await page.getByRole('button', { name: 'Add', exact: true }).click()
  await expect(page.getByRole('region', { name: 'Other' }).getByText('Мишка')).toBeVisible()

  // A desktop browser cannot share files, so the picture is downloaded.
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Share as picture' }).click()
  const file = await download
  expect(file.suggestedFilename()).toBe('office.png')
  const png = readFileSync(await file.path())
  expect(png.subarray(1, 4).toString()).toBe('PNG')
  expect(png.readUInt32BE(16)).toBe(1080) // phone-width picture
  if (process.env.E2E_SHARE_PNG) writeFileSync(process.env.E2E_SHARE_PNG, png)
  await expect(page.getByText('List saved as a picture')).toBeVisible()
  await page.getByRole('checkbox', { name: 'Tick Мишка' }).click()
  await expect(page.getByRole('checkbox', { name: 'Untick Мишка' })).toBeVisible()
  await page.getByRole('button', { name: /Remove ticked \(1\)/ }).click()
  await expect(page.getByText('Мишка')).toHaveCount(0)

  await page.reload()
  await expect(page.getByRole('heading', { name: 'Office' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Fixture shop' }).getByLabel('Quantity')).toHaveText('2')
})

test('on a phone the keyboard opening does not close the list menu', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto(`${prefix}/`)
  await page.getByLabel('API token').fill('e2e-token')
  await page.getByRole('button', { name: 'Connect', exact: true }).click()
  await page
    .getByRole('textbox', { name: /search/i })
    .first()
    .fill('ThinkPad T14')
  await page.getByRole('button', { name: 'Search', exact: true }).click()
  await page
    .getByRole('button', { name: /shopping list/ })
    .first()
    .click()
  const field = page.getByLabel('New list name').last()
  await field.click()
  // What an on-screen keyboard does: the viewport shrinks and the page scrolls.
  await page.setViewportSize({ width: 390, height: 480 })
  await page.mouse.wheel(0, 200)
  await expect(field).toBeVisible()
  await field.fill('Phone list')
  await page.getByRole('button', { name: 'Create list and add' }).click()
  await expect(page.getByText('Added to new list Phone list')).toBeVisible()
  await expect(page.getByRole('menuitemcheckbox', { name: /Phone list/ })).toHaveAttribute(
    'aria-checked',
    'true',
  )
})

test('property filters open a prefilled, editable watch modal', async ({ page, request }) => {
  await page.goto(`${prefix}/property`)
  await page.getByLabel('API token').fill('e2e-token')
  await page.getByRole('button', { name: 'Connect', exact: true }).click()
  await page.getByLabel('Maximum price', { exact: true }).fill('120000')
  await page.getByLabel('Minimum area').fill('60')
  await page.getByRole('button', { name: 'Track criteria' }).click()

  const dialog = page.getByRole('dialog', { name: 'New property watch' })
  await expect(dialog.getByLabel('Max price (€)')).toHaveValue('120000')
  await expect(dialog.getByLabel('Min area (m²)')).toHaveValue('60')
  await expect(dialog.getByText(/stored listings? match right now/)).toBeVisible()
  await dialog.getByLabel('Max price (€)').fill('100000')
  await dialog.getByLabel('Min rooms').fill('2')
  await dialog.getByRole('button', { name: 'Create watch' }).click()
  await expect(page.getByText('Property watch created')).toBeVisible()

  const watches = await (await request.get(`${prefix}/api/v1/watches`, { headers: token })).json()
  const property = watches.find((w: { type: string }) => w.type === 'real_estate')
  expect(property.criteria).toMatchObject({
    kind: 'real_estate',
    max_price_eur: 100000,
    min_area_m2: 60,
    min_rooms: 2,
  })
  expect(property.name).toContain('2+ rooms')
})

test('deal alerts can be switched off and on from the Deals page', async ({ page, request }) => {
  await page.goto(`${prefix}/deals`)
  await page.getByLabel('API token').fill('e2e-token')
  await page.getByRole('button', { name: 'Connect', exact: true }).click()
  await page.getByRole('button', { name: 'Turn off deal alerts' }).click()
  await expect(page.getByText('Deal alerts turned off')).toBeVisible()
  await expect(page.getByText(/Deal alerts are off/)).toBeVisible()
  let settings = await (await request.get(`${prefix}/api/v1/settings`, { headers: token })).json()
  expect(settings.deal_alerts_enabled).toBe(false)

  await page.getByRole('button', { name: 'Turn on deal alerts' }).click()
  await page.getByLabel('Which deals to include').selectOption('all')
  await expect(page.getByLabel('Which deals to include')).toHaveValue('all')
  settings = await (await request.get(`${prefix}/api/v1/settings`, { headers: token })).json()
  expect(settings).toMatchObject({ deal_alerts_enabled: true, deal_alerts_scope: 'all' })
})

test('property search takes several types and maps listings by neighbourhood', async ({ page, request }) => {
  await page.goto(`${prefix}/property`)
  await page.getByLabel('API token').fill('e2e-token')
  await page.getByRole('button', { name: 'Connect', exact: true }).click()
  await page.getByLabel('City, town or village').fill('Варна')

  // Listings sit at their neighbourhood centre; the three Виница flats share one marker.
  await expect(page.getByRole('heading', { name: /Map · 6 listings in 4 areas/ })).toBeVisible()
  await expect(page.locator('.pw-cluster, .pw-price').first()).toBeVisible()

  // Two property types at once.
  await page.getByLabel('Property types').first().click()
  const types = page.getByRole('group', { name: 'Property types' })
  await types.getByText('Apartment', { exact: true }).click()
  await types.getByText('House', { exact: true }).click()
  await expect(page.getByLabel('Property types').first()).toContainText('Apartment, House')
  await expect(page.getByRole('heading', { name: /Map · 4 listings in 2 areas/ })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Парцел' })).toHaveCount(0)
  await page.getByLabel('Property types').first().click()

  // Clicking a merged cluster zooms onto its areas; repeat until Виница stands alone.
  for (let i = 0; i < 5 && !(await page.locator('.pw-cluster', { hasText: /^3$/ }).count()); i++) {
    await page.locator('.pw-cluster').first().click()
    await page.waitForTimeout(400)
  }
  await page.locator('.pw-cluster', { hasText: /^3$/ }).click()
  const popup = page.locator('.leaflet-popup')
  await expect(popup.getByText('кв. Виница')).toBeVisible()
  await expect(popup.getByText('3 listings · €70K - €140K')).toBeVisible()
  await popup.getByRole('button', { name: /Show only this area/ }).click()
  await expect(page.getByLabel('Neighbourhoods').first()).toContainText(/Виница/)

  // The watch modal keeps both types.
  await page.getByRole('button', { name: 'Track criteria' }).click()
  const dialog = page.getByRole('dialog', { name: 'New property watch' })
  const chips = dialog.getByRole('group', { name: 'Property types' })
  await expect(chips.getByRole('button', { name: 'Apartment', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await expect(chips.getByRole('button', { name: 'House', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await dialog.getByRole('button', { name: 'Create watch' }).click()
  await expect(page.getByText('Property watch created')).toBeVisible()
  const watches = await (await request.get(`${prefix}/api/v1/watches`, { headers: token })).json()
  const created = watches.find(
    (w: { criteria: { property_types?: string[] } }) => w.criteria.property_types?.length,
  )
  expect(created.criteria.property_types).toEqual(['apartment', 'house'])
  expect(created.criteria.property_type).toBeUndefined()
})

test('install, preview, export and reimport an international source pack', async ({ page, request }) => {
  const pack = {
    schema_version: 1,
    id: 'e2e.germany',
    name: 'German fixture stores',
    version: '1.0.0',
    sources: [
      {
        id: 'desk_store',
        name: 'German desk store',
        country: 'DE',
        currency: 'EUR',
        language: 'de',
        timezone: 'Europe/Berlin',
        decimal_separator: ',',
        base_url: 'https://de-fixture.example',
        adapter: {
          type: 'html',
          search: { url: 'https://de-fixture.example/search?q={query}' },
          item: 'article',
          fields: {
            title: { selector: 'h2' },
            url: { selector: 'a', attr: 'href' },
            price: { selector: '.price' },
          },
          detail: { title: { selector: 'h1' }, price: { selector: '.price' } },
        },
      },
    ],
  }
  await page.goto(`${prefix}/sources`)
  await page.getByLabel('API token').fill('e2e-token')
  await page.getByRole('button', { name: 'Connect', exact: true }).click()
  await page.getByRole('button', { name: 'Add a pack' }).click()
  await page.getByLabel('Import source pack').setInputFiles({
    name: 'germany.json',
    mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(pack)),
  })
  await expect(page.getByRole('dialog', { name: 'Review German fixture stores' })).toBeVisible()
  await page.getByRole('button', { name: 'Edit rules first' }).click()
  await page.getByRole('button', { name: 'Preview products' }).click()
  await expect(page.getByText('1299.95 EUR', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Validate and review import' }).click()
  await page.getByLabel('Enable newly added sources').check()
  await page.getByRole('button', { name: 'Install selected sources' }).click()
  await expect(page.getByRole('heading', { name: 'German desk store' })).toBeVisible()
  await page.reload()
  await expect(page.getByRole('heading', { name: 'German desk store' })).toBeVisible()
  const installedPack = page.getByRole('article', { name: 'Installed pack German fixture stores' })
  await installedPack.getByRole('button', { name: 'Expand German fixture stores' }).click()
  const downloading = page.waitForEvent('download')
  await installedPack.getByRole('button', { name: 'Export', exact: true }).click()
  const downloaded = await downloading
  const exported = JSON.parse(readFileSync(await downloaded.path(), 'utf8'))
  expect(exported.sources[0].country).toBe('DE')
  const result = await request.post(`${prefix}/api/v1/source-packs/import`, {
    headers: token,
    data: { document: JSON.stringify(exported) },
  })
  expect((await result.json()).changed).toBe(false)
  const tracked = await request.post(`${prefix}/api/v1/track-url`, {
    headers: token,
    data: { url: 'https://de-fixture.example/products/desk' },
  })
  expect(tracked.ok()).toBeTruthy()

  // Share one store as a file, uninstall the pack, then bring it back from that file.
  await installedPack.getByRole('checkbox', { name: /German desk store/ }).click()
  const selectedDownload = page.waitForEvent('download')
  await installedPack.getByRole('button', { name: 'Export selected' }).click()
  const shared = await selectedDownload
  expect(shared.suggestedFilename()).toBe('e2e.germany.dropkeep.json')
  const sharedPath = await shared.path()
  expect(JSON.parse(readFileSync(sharedPath, 'utf8')).sources).toHaveLength(1)
  await installedPack.getByRole('button', { name: 'Remove pack' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Remove', exact: true }).click()
  // The store has a tracked offer, so it is kept and switched off rather than deleted.
  await expect(page.getByText(/1 store has price history/)).toBeVisible()
  await expect(installedPack).toHaveCount(0)
  await page.getByRole('button', { name: 'Add a pack' }).click()
  await page.getByLabel('Import source pack').setInputFiles(sharedPath)
  await page.getByRole('button', { name: 'Install 1 store' }).click()
  await expect(installedPack).toBeVisible()
})

test('getting started guides region setup and installs the demo pack', async ({ page }) => {
  await page.goto(`${prefix}/`)
  await page.getByLabel('API token').fill('e2e-token')
  await page.getByRole('button', { name: 'Connect', exact: true }).click()
  const guide = page.getByRole('region', { name: 'Getting started' })
  await expect(guide).toBeVisible()
  await expect(guide.getByText('Set your region (to do)')).toBeAttached()
  await guide.getByRole('button', { name: 'Set region' }).click()
  await expect(page).toHaveURL(`${prefix}/sources`)
  await page.getByRole('button', { name: 'Save preferences' }).click()
  await expect(page.getByText('Regional preferences saved')).toBeVisible()
  await page.getByRole('button', { name: 'Add a pack' }).click()
  const demo = page.getByRole('dialog').getByRole('article', { name: 'Practice: books in GBP' })
  await expect(demo.getByText('Good for a first try')).toBeVisible()
  await demo.getByRole('button', { name: 'Install', exact: true }).click()
  await expect(page.getByText(/Practice: books in GBP installed/)).toBeVisible()
  await expect(page.getByRole('article', { name: 'Installed pack Practice: books in GBP' })).toBeVisible()
  await page.getByRole('link', { name: 'Search' }).first().click()
  // Region saved, stores present and a watch exists from earlier tests: the guide is complete.
  await expect(page.getByRole('heading', { name: 'Find the right price' })).toBeVisible()
  await expect(guide).toHaveCount(0)
})

test('country-specific pages appear only once a matching store is installed', async ({ page, request }) => {
  await page.goto(`${prefix}/`)
  await page.getByLabel('API token').fill('e2e-token')
  await page.getByRole('button', { name: 'Connect', exact: true }).click()
  const menu = page.getByRole('navigation').first()
  // The fixture backend has a property site but no store with promotions.
  await expect(menu.getByRole('link', { name: 'Property' })).toBeVisible()
  await expect(menu.getByRole('link', { name: 'Promotions' })).toHaveCount(0)
  await page.goto(`${prefix}/promotions`)
  await expect(page.getByText('Nothing to show yet')).toBeVisible()
  const withPromotions = {
    schema_version: 1,
    id: 'e2e.promotions',
    version: '1.0.0',
    name: 'E2E Promotions',
    sources: [
      {
        id: 'promo_lidl',
        name: 'Lidl',
        country: 'BG',
        language: 'bg',
        currency: 'EUR',
        timezone: 'Europe/Sofia',
        kind: 'chain',
        base_url: 'https://www.lidl.bg',
        allowed_hosts: ['www.lidl.bg'],
        adapter: { type: 'builtin', name: 'promo_lidl' },
      },
    ],
  }
  const installed = await request.post(`${prefix}/api/v1/source-packs/import`, {
    headers: token,
    data: { document: JSON.stringify(withPromotions) },
  })
  expect(installed.ok()).toBeTruthy()
  await page.reload()
  await expect(menu.getByRole('link', { name: 'Promotions' })).toBeVisible()
  await expect(page.getByText('Nothing to show yet')).toHaveCount(0)
})

test('a broken pack file and an unfinished store explain what to fix', async ({ page }) => {
  await page.goto(`${prefix}/sources`)
  await page.getByLabel('API token').fill('e2e-token')
  await page.getByRole('button', { name: 'Connect', exact: true }).click()
  const broken = {
    schema_version: 1,
    id: 'e2e.broken',
    name: 'Broken',
    sources: [{ id: 'one', name: 'One' }],
  }
  await page.getByRole('button', { name: 'Add a pack' }).click()
  await page.getByLabel('Import source pack').setInputFiles({
    name: 'broken.json',
    mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(broken)),
  })
  const problems = page.getByRole('alert').filter({ hasText: 'This file could not be imported.' })
  await expect(problems).toBeVisible()
  await expect(problems.getByText('Store 1 ("One"): "country" is missing.')).toBeVisible()

  await page.getByRole('dialog').getByRole('button', { name: 'Close' }).click()
  await page.getByRole('button', { name: 'Add a source' }).click()
  await expect(page.getByRole('button', { name: 'Preview products' })).toBeDisabled()
  await expect(page.getByText(/Still needed: Country code/)).toBeVisible()
  // The demo store is a complete, working example.
  await page.getByRole('button', { name: 'Start from the demo store' }).click()
  await expect(page.getByRole('button', { name: 'Preview products' })).toBeEnabled()
  await expect(page.getByLabel(/Store name/)).toHaveValue('Books to Scrape (demo)')
})

test('settings cards render and the shared save keeps the schedule', async ({ page }) => {
  await page.goto(`${prefix}/settings`)
  await page.getByLabel('API token').fill('e2e-token')
  await page.getByRole('button', { name: 'Connect', exact: true }).click()
  for (const heading of ['API access', 'Telegram', 'Local LLM', 'Notifications & app', 'Maintenance']) {
    await expect(page.getByRole('heading', { name: heading })).toBeVisible()
  }
  await expect(page.getByRole('heading', { name: 'Move watches & preferences' })).toBeVisible()
  const digestHour = page.getByLabel('Digest hour')
  await digestHour.fill('6')
  await page.getByRole('button', { name: 'Save settings' }).click()
  await expect(page.getByText('Settings saved')).toBeVisible()
  await page.reload()
  await expect(page.getByLabel('Digest hour')).toHaveValue('6')
})

test('a source declares the key it needs and keeps it write-only', async ({ page, request }) => {
  const created = await request.post(`${prefix}/api/v1/source-packs/local/sources`, {
    headers: token,
    data: {
      activate: true,
      source: {
        id: 'keyed_shop',
        name: 'Keyed shop',
        country: 'DE',
        base_url: 'https://fixture.example',
        settings: [{ id: 'api_key', label: 'API key', type: 'secret', required: true }],
        adapter: {
          type: 'json',
          search: {
            url: 'https://fixture.example/api?q={query}',
            headers: { Authorization: 'Bearer {settings.api_key}' },
          },
          items: '/items',
          fields: { title: '/name', url: '/url' },
        },
      },
    },
  })
  expect(created.ok()).toBeTruthy()
  const { source_id: sourceId, needs_setup: needsSetup } = await created.json()
  expect(needsSetup).toEqual(['API key'])

  await page.goto(`${prefix}/sources`)
  await page.getByLabel('API token').fill('e2e-token')
  await page.getByRole('button', { name: 'Connect', exact: true }).click()
  const row = page.getByRole('article').filter({ hasText: 'Keyed shop' })
  await expect(row.getByText('needs setup')).toBeVisible()
  await expect(row.getByRole('button', { name: 'Run' })).toBeDisabled()
  await row.getByLabel('API key *').fill('e2e-secret-value')
  await row.getByRole('button', { name: 'Save settings' }).click()
  await expect(page.getByText('Keyed shop settings saved')).toBeVisible()
  await expect(row.getByText('needs setup')).toHaveCount(0)

  const state = await (
    await request.get(`${prefix}/api/v1/sources/${sourceId}/settings`, { headers: token })
  ).json()
  expect(state.fields[0].set).toBe(true)
  expect(JSON.stringify(state)).not.toContain('e2e-secret-value')
  await page.reload()
  await expect(page.getByText('e2e-secret-value')).toHaveCount(0)
})

test('search narrows to chosen stores', async ({ page }) => {
  await page.goto(`${prefix}/`)
  await page.getByLabel('API token').fill('e2e-token')
  await page.getByRole('button', { name: 'Connect', exact: true }).click()
  const stores = page.getByRole('group', { name: 'Stores to search' })
  await expect(stores.getByRole('button', { name: /All stores/ })).toHaveAttribute('aria-pressed', 'true')
  await page
    .getByRole('textbox', { name: /search/i })
    .first()
    .fill('ThinkPad T14')
  await page.getByRole('button', { name: 'Search', exact: true }).click()
  await expect(page.getByRole('link', { name: 'ThinkPad T14', exact: true }).first()).toBeVisible()
  await expect(page.getByLabel('Sort results')).toBeVisible()
  await expect(page.getByText(/of \d+ results?/)).toBeVisible()
})

test('the setup wizard sets the currency that prices and price fields then use', async ({
  page,
  request,
}) => {
  const before = await (await request.get(`${prefix}/api/v1/regional`, { headers: token })).json()
  // An installation that already has stores is never sent to the wizard.
  expect(before.setup_complete).toBe(true)
  try {
    await page.goto(`${prefix}/settings`)
    await page.getByLabel('API token').fill('e2e-token')
    await page.getByRole('button', { name: 'Connect', exact: true }).click()
    await page.getByRole('button', { name: 'Run setup again' }).click()
    await expect(page.getByRole('heading', { name: 'Set up Dropkeep' })).toBeVisible()
    await expect(page).toHaveURL(`${prefix}/setup`)

    // BGN has a fixed rate, so this works without a live exchange-rate lookup.
    await page.getByLabel('Currency').selectOption('BGN')
    await expect(page.getByText('Prices will look like')).toContainText('BGN')
    await page.getByRole('button', { name: 'Save and continue' }).click()
    await expect(page.getByRole('heading', { name: 'Which stores should it check?' })).toBeVisible()
    await page.getByRole('button', { name: 'Continue without stores' }).click()
    await expect(page.getByRole('heading', { name: 'Telegram' })).toBeVisible()
    await page.getByRole('button', { name: 'Finish' }).click()
    await expect(page.getByText('Dropkeep is ready')).toBeVisible()
    await expect(page).toHaveURL(`${prefix}/`)

    await expect(page.getByPlaceholder('Min BGN')).toBeVisible()
    const saved = await (await request.get(`${prefix}/api/v1/regional`, { headers: token })).json()
    expect(saved.currency).toBe('BGN')
    expect(saved.rate).toBeCloseTo(1.95583)
  } finally {
    await request.put(`${prefix}/api/v1/regional`, {
      headers: token,
      data: { locale: before.locale, timezone: before.timezone, currency: before.currency },
    })
  }
})

test('add a pack from a repository link, then refresh it from that link', async ({ page }) => {
  const store = (id: string, name: string, price = '.price') => ({
    id,
    name,
    country: 'DE',
    currency: 'EUR',
    base_url: `https://${id.replace('_', '-')}.example`,
    adapter: {
      type: 'html',
      search: { url: `https://${id.replace('_', '-')}.example/search?q={query}` },
      item: 'article',
      fields: {
        title: { selector: 'h2' },
        url: { selector: 'a', attr: 'href' },
        price: { selector: price },
      },
    },
  })
  const pack = (version: string, sources: object[]) => ({
    schema_version: 1,
    id: 'e2e.linked',
    name: 'Linked fixture stores',
    version,
    sources,
  })
  const repo = 'https://github.com/someone/packs'
  const fileUrl = 'https://raw.githubusercontent.com/someone/packs/main/packs/linked.dropkeep.json'
  const first = JSON.stringify(pack('1.0.0', [store('lamp_store', 'Lamp store')]))
  const second = JSON.stringify(
    pack('1.1.0', [store('lamp_store', 'Lamp store', '.sale'), store('rug_store', 'Rug store')]),
  )
  // Only the calls that would reach GitHub are stubbed; installing and applying run for real.
  await page.route('**/api/v1/source-packs/link', async (route) => {
    const { url } = route.request().postDataJSON()
    await route.fulfill({
      json:
        url === repo
          ? { kind: 'repo', repo: 'someone/packs', packs: [{ name: 'linked.dropkeep.json', url: fileUrl }] }
          : { kind: 'pack', url: fileUrl, document: first },
    })
  })
  await page.route('**/api/v1/source-packs/e2e.linked/refresh/preview', (route) =>
    route.fulfill({
      json: {
        document: second,
        plan: {
          pack_id: 'e2e.linked',
          name: 'Linked fixture stores',
          from_version: '1.0.0',
          to_version: '1.1.0',
          updated: [{ id: 'lamp_store', name: 'Lamp store' }],
          added: [{ id: 'rug_store', name: 'Rug store' }],
          dropped: [],
          changed: true,
        },
      },
    }),
  )

  await page.goto(`${prefix}/sources`)
  await page.getByLabel('API token').fill('e2e-token')
  await page.getByRole('button', { name: 'Connect', exact: true }).click()
  await page.getByRole('button', { name: 'Add a pack' }).click()
  await page.getByLabel('Pack file or GitHub repository').fill(repo)
  await page.getByRole('button', { name: 'Fetch pack' }).click()
  const listing = page.getByLabel('Packs in someone/packs')
  await listing.getByRole('button', { name: 'Review' }).click()
  await expect(page.getByText('From raw.githubusercontent.com/someone/packs', { exact: false })).toBeVisible()
  await page.getByRole('button', { name: 'Install 1 store' }).click()

  const installed = page.getByRole('article', { name: 'Installed pack Linked fixture stores' })
  await expect(installed.getByText(/from github\.com\/someone\/packs/)).toBeVisible()
  await installed.getByRole('button', { name: 'Refresh' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByText('Version 1.0.0 to 1.1.0.')).toBeVisible()
  await expect(dialog.getByText('Rug store')).toBeVisible()
  await dialog.getByRole('button', { name: 'Apply update' }).click()
  await expect(page.getByText('Linked fixture stores updated to 1.1.0')).toBeVisible()
  await expect(installed.getByText(/^1\.1\.0, 2 stores/)).toBeVisible()
})
