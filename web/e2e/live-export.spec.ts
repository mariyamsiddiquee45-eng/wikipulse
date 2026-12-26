import { expect, test } from '@playwright/test'
import type { Day, Manifest } from '../src/data/types'

test.skip(process.env.WIKIPULSE_VERIFY_LIVE !== '1', 'Requires a fresh Wikimedia export')

test('live export matches the archive controls and daily view', async ({ page, request }) => {
  const response = await request.get('/data/manifest.json')
  expect(response.ok()).toBe(true)
  const manifest = (await response.json()) as Manifest
  const yesterday = new Date(Date.now() - 86_400_000).toISOString().slice(0, 10)
  const dataThrough = manifest.data_through
  if (!dataThrough) throw new Error('The live export has no data watermark')
  const ageDays =
    (Date.parse(`${yesterday}T00:00:00Z`) - Date.parse(`${dataThrough}T00:00:00Z`)) / 86_400_000
  expect(ageDays).toBeGreaterThanOrEqual(0)
  expect(ageDays).toBeLessThanOrEqual(3)
  expect(manifest.last_day).toBe(dataThrough)
  const dailyResponse = await request.get(`/data/days/${dataThrough}.json`)
  expect(dailyResponse.ok()).toBe(true)
  const day = (await dailyResponse.json()) as Day

  await page.goto(`/d/${dataThrough}`)
  const archive = page.getByLabel('Choose archive day')
  await expect(archive).toHaveValue(String(manifest.days.indexOf(dataThrough)))
  await expect(archive.locator('option')).toHaveCount(manifest.days.length)
  const members = day.events.flatMap((e) => e.members)
  const ranked = page.getByRole('region', { name: 'Daily movers' })
  await expect(ranked.locator('sup')).toHaveText(String(members.length))
  if (members.length) {
    const excess = (m: (typeof members)[number]) => Math.max(0, m.views - (m.baseline ?? m.views))
    members.sort((a, b) => excess(b) - excess(a) || b.views - a.views)
    await expect(ranked.locator('li b').first()).toHaveText(members[0].title)
  }
})
