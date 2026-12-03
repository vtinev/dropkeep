import { expect, test } from '@playwright/test'

test.use({ locale: 'en-US', timezoneId: 'America/New_York' })

test('an empty installation opens the wizard, prefilled from the browser', async ({ page }) => {
  let regional = {
    configured: false,
    setup_complete: false,
    locale: 'en-GB',
    timezone: 'UTC',
    currency: 'EUR',
    rate: 1 as number,
    currencies: ['BGN', 'EUR', 'GBP', 'USD'],
    rate_note: '',
  }
  const installed: unknown[] = []
  const pack = {
    schema_version: 1,
    id: 'demo.books',
    name: 'Demo bookshop',
    version: '1.0.0',
    description: 'A practice store.',
    sources: [{ id: 'books', name: 'Books', country: 'GB', adapter: { type: 'builtin', name: 'books' } }],
  }

  await page.route('**/api/v1/**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const json = (body: unknown) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
    if (url.pathname === '/api/v1/regional/setup-complete') {
      regional = { ...regional, setup_complete: true }
      return json(regional)
    }
    if (url.pathname === '/api/v1/regional') {
      if (request.method() === 'PUT') {
        const body = request.postDataJSON()
        regional = { ...regional, ...body, configured: true, rate: body.currency === 'USD' ? 1.25 : 1 }
      }
      return json(regional)
    }
    if (url.pathname === '/api/v1/source-packs/bundled') return json([pack])
    if (url.pathname === '/api/v1/source-packs/import') {
      installed.push({ document: pack, can_rollback: false })
      return json({})
    }
    if (url.pathname === '/api/v1/source-packs') return json(installed)
    if (url.pathname === '/api/v1/telegram/status')
      return json({ configured: false, paired: false, bot_username: null })
    return json([])
  })

  await page.goto('/')
  await page.getByLabel('API token').fill('test-token')
  await page.getByRole('button', { name: 'Connect' }).click()

  await expect(page.getByRole('heading', { name: 'Set up PriceWatch' })).toBeVisible()
  await expect(page.getByLabel('Language and number format')).toHaveValue('en-US')
  await expect(page.getByLabel('Timezone for alerts')).toHaveValue('America/New_York')
  await expect(page.getByLabel('Currency')).toHaveValue('USD')
  await expect(page.getByText('Prices will look like $1,234.50.')).toBeVisible()
  await page.getByRole('button', { name: 'Save and continue' }).click()

  await page.getByRole('checkbox', { name: 'Demo bookshop' }).click()
  await page.getByRole('button', { name: 'Install and continue' }).click()
  await page.getByRole('button', { name: 'Finish' }).click()

  await expect(page.getByRole('heading', { name: 'Find the right price' })).toBeVisible()
  expect(installed).toHaveLength(1)
  expect(regional).toMatchObject({ currency: 'USD', setup_complete: true })

  // Finished once, it stays out of the way.
  await page.reload()
  await expect(page).toHaveURL(/\/sources$/)
  await expect(page.getByRole('heading', { name: 'Set up PriceWatch' })).toHaveCount(0)
})
