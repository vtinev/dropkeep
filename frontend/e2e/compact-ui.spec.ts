import { expect, test } from '@playwright/test'

test('mobile navigation and watch dialog return keyboard focus', async ({ page }) => {
  await page.route('**/api/v1/**', (route) => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/regional')) {
      return route.fulfill({
        json: {
          configured: true,
          setup_complete: true,
          locale: 'en-GB',
          timezone: 'UTC',
          currency: 'EUR',
          currencies: ['EUR'],
          rate: 1,
          rate_note: '',
        },
      })
    }
    if (path.endsWith('/overview')) {
      return route.fulfill({ json: { offers: 0, listings: 0, new_last_24h: 0 } })
    }
    if (path.endsWith('/sources/health') || path.endsWith('/sources')) {
      return route.fulfill({ json: [{ slug: 'fixture', name: 'Fixture store' }] })
    }
    if (path.endsWith('/search/stream')) {
      const results = [125, null].map((price, index) => ({
        kind: 'listing',
        id: index + 1,
        source_slug: 'fixture',
        source_name: 'Fixture store',
        title: index
          ? 'A long product name that wraps without pushing the price or tracking action off screen'
          : 'ThinkPad T14',
        url: `https://example.com/${index}`,
        price_eur: price,
        price,
        currency: 'EUR',
        image_url: null,
        product_id: null,
        seller: null,
        relevance_score: 1,
      }))
      const body =
        results
          .map(
            (result) =>
              `event: results\ndata: ${JSON.stringify({ source: 'fixture', results: [result] })}\n\n`,
          )
          .join('') + 'event: done\ndata: {}\n\n'
      return route.fulfill({ contentType: 'text/event-stream', body })
    }
    return route.fulfill({ json: [] })
  })
  await page.goto('/')
  await page.getByLabel('API token').fill('test-token')
  await page.getByRole('button', { name: 'Connect' }).click()
  const search = page.getByRole('textbox', { name: 'Search products' })
  await search.fill('ThinkPad')
  await page
    .locator('form')
    .filter({ has: search })
    .getByRole('button', { name: 'Search', exact: true })
    .click()
  const rows = page.locator('article.comparison-row')
  await expect(rows).toHaveCount(2)
  await page.setViewportSize({ width: 1024, height: 900 })
  const priceEdges = await rows
    .locator('p.tnum')
    .evaluateAll((prices) => prices.map((price) => price.getBoundingClientRect().right))
  expect(Math.abs(priceEdges[0] - priceEdges[1])).toBeLessThanOrEqual(2)

  for (const width of [1440, 1024, 820, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 844 })
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(width)
  }

  await page.setViewportSize({ width: 390, height: 844 })
  const track = rows.first().getByRole('button', { name: 'Track search' })
  await track.click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(track).toBeFocused()
  await expect(rows).toHaveCount(2)
  const palette = page.getByRole('button', { name: 'Open command palette' })
  await palette.click()
  await expect(page.getByPlaceholder('Jump to a page or search products…')).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(page.getByPlaceholder('Jump to a page or search products…')).toHaveCount(0)
  const menu = page.getByRole('button', { name: 'Open navigation' })
  await menu.focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: 'Close navigation' })).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(menu).toBeFocused()
  await expect(page.getByRole('link', { name: 'Watches' })).toHaveCount(0)
  await menu.click()
  await page.getByRole('link', { name: 'Watches' }).click()
  await expect(page.getByRole('main')).toBeFocused()
  await expect(page.locator('#primary-navigation [aria-current=page]')).toHaveText('Watches')
  const create = page.getByRole('button', { name: 'New watch' })
  await create.click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(create).toBeFocused()
})
