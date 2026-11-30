import { expect, test } from '@playwright/test'

const now = new Date().toISOString()

test('connect, create, edit, mute and delete a watch', async ({ page }) => {
  let watches: Record<string, unknown>[] = []

  await page.route('**/api/v1/**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
    if (url.pathname === '/api/v1/sources') return json([])
    if (url.pathname === '/api/v1/analytics/overview')
      return json({
        products: 0,
        offers: 0,
        listings: 0,
        real_estate: 0,
        price_points: 0,
        new_last_24h: 0,
        sources_enabled: 0,
        sources_attention: 0,
      })
    if (url.pathname === '/api/v1/watches' && request.method() === 'GET') return json(watches)
    if (url.pathname === '/api/v1/watches/preview')
      return json({
        total: 2,
        more: false,
        items: [
          {
            kind: 'listing',
            id: 7,
            title: 'ThinkPad T14 Gen 4',
            url: 'https://example.com/7',
            price_eur: 650,
            source_name: 'OLX',
            seller: null,
          },
        ],
      })
    if (url.pathname === '/api/v1/watches' && request.method() === 'POST') {
      const body = request.postDataJSON()
      watches = [
        {
          id: 1,
          type: 'search',
          name: body.name || body.query,
          enabled: true,
          product_id: null,
          target_price_eur: null,
          notify_on: 'any_drop',
          drop_threshold_pct: 5,
          query: body.query,
          source_ids: [],
          criteria: body.criteria,
          notify_instant: true,
          include_in_digest: true,
          muted_until: null,
          last_checked_at: null,
          last_triggered_at: null,
          check_interval_minutes: body.check_interval_minutes,
          created_at: now,
        },
      ]
      return json(watches[0], 201)
    }
    if (url.pathname === '/api/v1/watches/1' && request.method() === 'PATCH') {
      watches[0] = { ...watches[0], ...request.postDataJSON() }
      return json(watches[0])
    }
    if (url.pathname === '/api/v1/watches/1/mute') {
      const muted =
        url.searchParams.get('hours') === '0' ? null : new Date(Date.now() + 86_400_000).toISOString()
      watches[0] = { ...watches[0], muted_until: muted }
      return json({ muted_until: muted })
    }
    if (url.pathname === '/api/v1/watches/1' && request.method() === 'DELETE') {
      watches = []
      return route.fulfill({ status: 204 })
    }
    return json([])
  })

  await page.goto('/')
  await page.getByLabel('API token').fill('test-token')
  await page.getByRole('button', { name: 'Connect' }).click()
  await page.getByRole('link', { name: 'Watches' }).click()
  await page.getByRole('button', { name: 'New watch' }).click()
  await page.getByLabel('Search query').fill('ThinkPad T14')
  await page.getByLabel('Name (optional)').fill('Work laptop')
  await page.getByLabel('Leave out words').fill('broken, parts only')
  await expect(page.getByText('stored items match right now')).toBeVisible()
  await expect(page.getByText('ThinkPad T14 Gen 4')).toBeVisible()
  const created = page.waitForRequest(
    (request) => request.url().endsWith('/api/v1/watches') && request.method() === 'POST',
  )
  await page.getByRole('button', { name: 'Create watch' }).click()
  const body = (await created).postDataJSON()
  expect(body).toMatchObject({
    type: 'search',
    query: 'ThinkPad T14',
    name: 'Work laptop',
    send_existing: true,
    criteria: { exclude_words: ['broken', 'parts only'] },
  })

  await expect(page.getByText('Work laptop')).toBeVisible()
  await page.getByRole('button', { name: 'Edit' }).click()
  await page.getByLabel('Name').fill('ThinkPad deal')
  await page.getByRole('button', { name: 'Save changes' }).click()
  await expect(page.getByText('ThinkPad deal')).toBeVisible()

  await page.getByRole('button', { name: 'Mute 24h' }).click()
  await expect(page.getByText(/Muted until/)).toBeVisible()
  page.on('dialog', (dialog) => dialog.accept())
  await page.getByRole('button', { name: 'Delete' }).click()
  await expect(page.getByText('Nothing tracked yet')).toBeVisible()
})
