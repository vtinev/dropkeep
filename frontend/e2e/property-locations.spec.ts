import { expect, test } from '@playwright/test'

test('region and village filters carry into property watches and reset together', async ({ page }) => {
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url())
    const json = (body: unknown) =>
      route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) })
    // The menu and the property page read installed store kinds from /sources/health.
    if (url.pathname.endsWith('/sources') || url.pathname.endsWith('/sources/health'))
      return json([
        { id: 1, slug: 'bg_property', name: 'Property', country: 'BG', kind: 'real_estate', enabled: true },
      ])
    if (url.pathname.endsWith('/property-locations'))
      return json({
        regions: ['Бургас', 'Варна'],
        cities:
          url.searchParams.get('region') === 'Варна'
            ? [
                { value: 'Звездица', id: 591 },
                { value: 'Аксаково', id: 555 },
              ]
            : [],
      })
    if (url.pathname.endsWith('/listing-facets'))
      return json({ cities: [{ value: 'Варна', count: 0 }], districts: [], property_types: [] })
    if (url.pathname.endsWith('/listing-map')) return json({ total: 0, placed: 0, groups: [] })
    if (url.pathname.endsWith('/watches/preview')) return json({ total: 0, more: false, items: [] })
    return json([])
  })
  await page.goto('/property')
  await page.getByLabel('API token').fill('test-token')
  await page.getByRole('button', { name: 'Connect', exact: true }).click()
  await page.getByLabel('Region', { exact: true }).selectOption('Варна')
  const settlement = page.getByLabel('City, town or village')
  await expect(page.locator('datalist option[value="Звездица"]')).toHaveCount(1)
  const filtered = page.waitForRequest((request) => {
    const url = new URL(request.url())
    return (
      url.pathname.endsWith('/listings') &&
      url.searchParams.get('region') === 'Варна' &&
      url.searchParams.get('city') === 'Звездица'
    )
  })
  await settlement.fill('Звездица')
  await filtered
  await expect(page.getByRole('button', { name: 'Refresh sources' })).toBeEnabled()
  await page.getByRole('button', { name: 'Track criteria' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByLabel('Region', { exact: true })).toHaveValue('Варна')
  await expect(dialog.getByLabel('City, town or village')).toHaveValue('Звездица')
  await dialog.getByLabel('Region', { exact: true }).selectOption('Бургас')
  await expect(dialog.getByLabel('City, town or village')).toHaveValue('')
})
