import { expect, test } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'

test.skip(
  process.env.WIKIPULSE_VERIFY_ACCURACY !== '1',
  'Requires issued forecasts and timeline data',
)

test('axe: fully loaded ranking and forecast coverage', async ({ page }) => {
  await page.goto('/status')
  await page.waitForSelector('.status-facts')
  await page.evaluate(() => document.fonts.ready)
  const axe = await new AxeBuilder({ page }).analyze()
  await expect(page.locator('.status-era progress')).toHaveCount(2)
  expect(axe.violations.map((v) => [v.id, v.nodes.map((n) => n.target)])).toEqual([])
})

test('data status links a real release to history and live trials', async ({ page, request }) => {
  await page.goto('/')
  await page.getByRole('link', { name: 'Data status' }).click()
  await expect(page.getByRole('heading', { name: 'Data status' })).toBeVisible()
  await expect(page.getByText(/daily editions published/)).toBeVisible()
  await expect(page.getByText(/eligible days/).first()).toBeVisible()
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(page.locator('body')).not.toContainText(/\.duckdb|operations\/|\/home\//)
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
  ).toBeLessThanOrEqual(1)
  await expect(page.getByText('Newest issued prediction')).toBeVisible()
  await page
    .getByRole('navigation', { name: 'Related pages' })
    .getByRole('link', { name: 'Forecast accuracy' })
    .click()
  await expect(page.getByRole('heading', { name: 'Live model trials' })).toBeVisible()
  const report = await (await request.get('/data/pulse/league.json')).json()
  await expect(page.getByText(/Selected for the next issue/)).toContainText(
    `${report.mature} recent issues`,
  )
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
  ).toBeLessThanOrEqual(1)
  await page.goBack()
  await page.getByRole('link', { name: 'Historical rankings', exact: true }).first().click()
  await expect(page).toHaveURL(/\/history/)
})
