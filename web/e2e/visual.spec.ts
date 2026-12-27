import { test, expect, type Page } from '@playwright/test'

async function fits(page: Page) {
  await page.evaluate(() => document.fonts.ready)
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth),
  ).toBeLessThanOrEqual(1)
}

test('navigation stays on one line across phone and tablet widths', async ({ page }) => {
  await page.goto('/')
  await expect(page.locator('.brand')).toBeVisible()
  for (const width of [320, 360, 390, 441, 600, 721, 768, 921]) {
    await page.setViewportSize({ width, height: 800 })
    await fits(page)
    const brand = page.locator('.brand')
    expect(await brand.evaluate((el) => el.getBoundingClientRect().height)).toBeLessThanOrEqual(40)
    const search = await page.getByLabel('Search the archive').boundingBox()
    expect(search!.x + search!.width).toBeLessThanOrEqual(width)
  }
})

test('charts and long titles fit small screens without clipping controls', async ({
  page,
  request,
}) => {
  const catalog: string[][] = await (await request.get('/data/index.json')).json()
  const [longest] = catalog.sort((a, b) => b[1].length - a[1].length)
  await page.goto('/')
  await expect(page.locator('.wave svg')).toBeVisible()
  await fits(page)
  await page.goto(`/a/${longest[0]}`)
  await expect(page.locator('h1')).toHaveText(longest[1])
  await fits(page)
  const slugs = catalog.slice(0, 3).map(([s]) => s)
  await page.goto(`/compare?pages=${slugs.join(',')}`)
  await expect(page.locator('.readouts strong')).toHaveCount(slugs.length)
  await fits(page)
  await expect(page.locator('.graph svg')).toBeVisible()
  await page.getByText('Daily counts').click()
  await fits(page)
})

test('published follow-up matches the daily series and links to full counts', async ({
  page,
  request,
}) => {
  await page.goto('/')
  const slug = await page.evaluate(
    () => (window as Window & { __EDITION__?: { followups: string[] } }).__EDITION__?.followups[0],
  )
  test.skip(!slug, 'No follow-up cohort in this export')
  const records = await (await request.get(`/data/after/${slug}.json`)).json()
  await page.goto(`/a/${slug}`)
  await expect(page.getByText('Did the attention last?')).toBeVisible()
  await page.getByText('Expected and recorded counts').click()
  const rows = page.locator('.after + details tbody tr')
  await expect(rows).toHaveCount(records.length)
  await expect(rows.first().locator('td').last()).toHaveText(
    records[0].actual.toLocaleString('en-US'),
  )
  await fits(page)
})
