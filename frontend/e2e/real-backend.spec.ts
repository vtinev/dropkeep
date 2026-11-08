import { readFileSync, writeFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'

const prefix = process.env.E2E_PREFIX || ''
const token = { Authorization: 'Bearer e2e-token' }

test('search, track, price drop, delivery, export and prefixed navigation', async ({ page, request }) => {
  await page.goto(`${prefix}/`)
  await page.getByLabel('API token').fill('e2e-token')
  await page.getByRole('button', { name: 'Connect', exact: true }).click()
  await page.getByRole('textbox', { name: /search/i }).first().fill('ThinkPad T14')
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
  await page.getByRole('textbox', { name: /search/i }).first().fill('ThinkPad T14')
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
  await page.getByRole('textbox', { name: /search/i }).first().fill('ThinkPad T14')
  await page.getByRole('button', { name: 'Search', exact: true }).click()
  await page.getByRole('button', { name: /shopping list/ }).first().click()
  const field = page.getByLabel('New list name').last()
  await field.click()
  // What an on-screen keyboard does: the viewport shrinks and the page scrolls.
  await page.setViewportSize({ width: 390, height: 480 })
  await page.mouse.wheel(0, 200)
  await expect(field).toBeVisible()
  await field.fill('Phone list')
  await page.getByRole('button', { name: 'Create list and add' }).click()
  await expect(page.getByText('Added to new list Phone list')).toBeVisible()
  await expect(page.getByRole('menuitemcheckbox', { name: /Phone list/ })).toHaveAttribute('aria-checked', 'true')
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
  expect(property.criteria).toMatchObject({ kind: 'real_estate', max_price_eur: 100000, min_area_m2: 60, min_rooms: 2 })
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
  await expect(popup.getByText('3 listings · €70k – €140k')).toBeVisible()
  await popup.getByRole('button', { name: /Show only this area/ }).click()
  await expect(page.getByLabel('Neighbourhoods').first()).toContainText(/Виница/)

  // The watch modal keeps both types.
  await page.getByRole('button', { name: 'Track criteria' }).click()
  const dialog = page.getByRole('dialog', { name: 'New property watch' })
  const chips = dialog.getByRole('group', { name: 'Property types' })
  await expect(chips.getByRole('button', { name: 'Apartment', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(chips.getByRole('button', { name: 'House', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await dialog.getByRole('button', { name: 'Create watch' }).click()
  await expect(page.getByText('Property watch created')).toBeVisible()
  const watches = await (await request.get(`${prefix}/api/v1/watches`, { headers: token })).json()
  const created = watches.find((w: { criteria: { property_types?: string[] } }) => w.criteria.property_types?.length)
  expect(created.criteria.property_types).toEqual(['apartment', 'house'])
  expect(created.criteria.property_type).toBeUndefined()
})
