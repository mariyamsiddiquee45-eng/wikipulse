import { createHash } from 'node:crypto'
import { expect, test, type Page } from '@playwright/test'

type IndexedRecord = {
  id: string
  mode: string
  issue: string
  advance?: unknown
  originalSha256?: unknown
}

type OriginalIssue = {
  mode?: unknown
  pages?: {
    forecast?: {
      outlook?: { actual?: unknown }[]
    } | null
  }[]
}

const DIGEST = /^[0-9a-f]{64}$/

const isDigest = (value: unknown): value is string =>
  typeof value === 'string' && DIGEST.test(value)

async function fits(page: Page) {
  await page.evaluate(() => document.fonts.ready)
  const overflow = await page.evaluate(() => ({
    document: document.documentElement.scrollWidth - window.innerWidth,
    body: document.body.scrollWidth - window.innerWidth,
  }))
  expect(overflow.document).toBeLessThanOrEqual(1)
  expect(overflow.body).toBeLessThanOrEqual(1)
}

test.skip(
  process.env.WIKIPULSE_VERIFY_ACCURACY !== '1',
  'Requires published advance watchlists with frozen originals',
)

test('indexed watchlists agree with the public accuracy record', async ({ page, request }) => {
  const indexResponse = await request.get('/data/pulse/index.json')
  expect(indexResponse.ok()).toBe(true)
  const records = (await indexResponse.json()) as IndexedRecord[]
  expect(Array.isArray(records)).toBe(true)

  const issued = records.filter((record) => record.mode === 'issued' && record.advance != null)
  expect(issued.length).toBeGreaterThan(0)
  const newest = [...issued].sort(
    (a, b) => b.issue.localeCompare(a.issue) || b.id.localeCompare(a.id),
  )[0]

  const published = issued
    .filter((record): record is IndexedRecord & { originalSha256: string } =>
      isDigest(record.originalSha256),
    )
    .sort((a, b) => b.issue.localeCompare(a.issue) || b.id.localeCompare(a.id))
  expect(published.length).toBeGreaterThan(0)
  const newestOriginal = published[0]

  await page.goto('/pulse')
  await expect(page.locator('[aria-label="Issued results"] tbody tr')).toHaveCount(
    records.filter((r) => r.mode === 'issued').length,
  )
  const accuracyLink = page.getByRole('link', { name: 'Forecast accuracy' })
  await expect(accuracyLink).toBeVisible()
  await accuracyLink.click()
  await expect(page).toHaveURL(/\/accuracy$/)
  await expect(page.locator('h1')).toContainText('Forecast accuracy')

  const progress = page.getByRole('progressbar', { name: 'Advance collection' })
  await expect(progress).toBeVisible()
  await expect(progress).toHaveAttribute('aria-valuenow', String(Math.min(90, issued.length)))

  const originalLink = page.getByRole('link', { name: 'Original JSON' }).first()
  await expect(originalLink).toBeVisible()
  const originalHref = await originalLink.getAttribute('href')
  expect(originalHref).toBeTruthy()
  if (!originalHref) throw new Error('Original JSON link has no href')
  const originalResponse = await request.get(originalHref)
  expect(originalResponse.ok()).toBe(true)
  const originalBytes = await originalResponse.body()
  expect(createHash('sha256').update(originalBytes).digest('hex')).toBe(
    newestOriginal.originalSha256,
  )

  const original = JSON.parse(originalBytes.toString('utf8')) as OriginalIssue
  expect(original.mode).toBe('issued')
  let points = 0
  let scored = 0
  for (const row of original.pages ?? []) {
    for (const point of row.forecast?.outlook ?? []) {
      points += 1
      if (point.actual !== null) scored += 1
    }
  }
  expect(points).toBeGreaterThan(0)
  expect(scored).toBe(0)

  await fits(page)
  for (const width of [320, 360, 390, 441, 600, 721, 768, 921]) {
    await page.setViewportSize({ width, height: 900 })
    await fits(page)
  }

  const issueLink = page.locator(`a[href="/pulse?issue=${newest.id}"]`).first()
  await expect(issueLink).toBeVisible()
  await issueLink.click()
  await expect(page).toHaveURL(new RegExp(`/pulse\\?issue=${newest.id}$`))
  await expect(page.getByLabel('Choose watchlist issue')).toHaveValue(newest.id)
})
