import { expect, test } from '@playwright/test'

test('daily dashboard fits the viewport', async ({ page }, testInfo) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Wikipedia pageview spikes' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Event rankings' })).toBeVisible()
  const overflow = await page
    .locator('html')
    .evaluate((root) => root.scrollWidth > root.clientWidth)
  expect(overflow).toBe(false)
  await testInfo.attach('Daily dashboard', {
    body: await page.screenshot(),
    contentType: 'image/png',
  })
})

test('methods results fit the viewport', async ({ page }) => {
  await page.goto('/methods')
  await expect(page.getByRole('heading', { name: 'Pageview forecasting' })).toBeVisible()
  const overflow = await page
    .locator('html')
    .evaluate((root) => root.scrollWidth > root.clientWidth)
  expect(overflow).toBe(false)
})
