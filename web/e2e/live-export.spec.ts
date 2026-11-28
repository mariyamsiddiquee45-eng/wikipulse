import { expect, test } from '@playwright/test'
import type { Day, Manifest } from '../src/data/types'

test.skip(process.env.WIKIPULSE_VERIFY_LIVE !== '1', 'Requires a fresh Wikimedia export')

test('live export matches the archive controls and daily view', async ({ page, request }) => {
  const response = await request.get('/data/manifest.json')
  expect(response.ok()).toBe(true)
  const manifest = (await response.json()) as Manifest
  const yesterday = new Date(Date.now() - 86_400_000).toISOString().slice(0, 10)
  expect(manifest.data_through).toBe(yesterday)
  expect(manifest.last_day).toBe(yesterday)
  const dailyResponse = await request.get(`/data/days/${yesterday}.json`)
  expect(dailyResponse.ok()).toBe(true)
  const day = (await dailyResponse.json()) as Day

  await page.goto(`/d/${yesterday}`)
  await expect(page.getByLabel(/Archive/)).toHaveValue(yesterday)
  await expect(page.getByLabel(/Archive/).locator('option')).toHaveCount(manifest.days.length)
  const rank = page.getByRole('region', { name: 'Event rankings' })
  await expect(rank.locator('.event-item')).toHaveCount(day.events.length)
  if (day.traffic?.length) {
    const traffic = page.getByRole('region', { name: 'Article traffic' })
    await expect(traffic.getByRole('listitem')).toHaveCount(day.traffic.length)
    await expect(traffic.getByRole('link').first()).toHaveText(day.traffic[0].title)
  }
})
