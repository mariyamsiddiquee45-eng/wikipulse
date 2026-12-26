import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

async function openComparableEdition(page: Page, count: number) {
  await page.goto('/')
  const rows = page.locator('li .entryTitle b')
  await expect(page.locator('.caption strong').first()).toBeVisible()
  const latest = await page.evaluate(() => window.__EDITION__!.editions.at(-1)!.count)
  if (latest < 2) {
    await expect(page.getByRole('link', { name: /compare top two/i })).toHaveCount(0)
    if (latest === 1) await expect(page.locator('.caption strong').first()).toHaveText(/· 1 page$/)
  }
  if (latest < count) {
    // A real edition may contain just one mover. Exercise comparison on a populated date.
    const index = await page.evaluate(
      (min) => window.__EDITION__!.editions.findLastIndex((day) => day.count >= min),
      count,
    )
    expect(index).toBeGreaterThanOrEqual(0)
    await page.getByLabel('Choose archive day').selectOption(String(index))
  }
  await expect(rows.nth(count - 1)).toBeVisible()
}

async function accessible(page: Page) {
  const results = await new AxeBuilder({ page }).analyze()
  expect(
    results.violations.map((v) => [v.id, v.nodes.map((n) => [n.target, n.failureSummary])]),
  ).toEqual([])
}

test('axe: front page, story, article and comparison', async ({ page }) => {
  await page.goto('/')
  await expect(page.locator('.headline')).toBeVisible()
  await accessible(page)
  await page.getByRole('link', { name: /explore the story/i }).click()
  await expect(page.getByRole('heading', { name: 'How it built up' })).toBeVisible()
  await accessible(page)
  await page.getByRole('link', { name: /open full history/i }).click()
  await expect(page.getByText('Days that stood out')).toBeVisible()
  await accessible(page)
  await openComparableEdition(page, 2)
  await page.getByRole('link', { name: /compare top two/i }).click()
  await expect(page.getByText('Compare attention')).toBeVisible()
  await accessible(page)
})

test('rank, narrow by subject and open the right story after reload', async ({ page }) => {
  await page.goto('/')
  await page.getByLabel('Rank by').selectOption('views')
  const counts = await page.locator('.entry .views').allTextContents()
  const views = counts.map((c) => Number(c.replaceAll(',', '')))
  expect(views).toEqual([...views].sort((a, b) => b - a))
  const filter = page.locator('.filters button').nth(1)
  const chosen = (await filter.innerText()).replace(/\s*\d+$/, '').trim()
  await filter.click()
  await expect(filter).toHaveAttribute('aria-pressed', 'true')
  await page.reload()
  await expect(page.locator('li .entryTitle small').first()).toContainText(chosen)
  const top = page.locator('li .entry').first()
  const name = await top.locator('b').innerText()
  await top.click()
  await page.reload()
  await expect(page.locator('h1')).toHaveText(name)
  await expect(page.locator('.bars svg')).toHaveCount(28)
})

test('keyboard search selects the exact title and date inspection uses real counts', async ({
  page,
}) => {
  await page.goto('/')
  const title = await page.locator('.entryTitle b').first().innerText()
  await page.keyboard.press('/')
  const box = page.getByRole('combobox', { name: 'Search article titles' })
  await box.fill('zzzznotinthedictionary')
  await expect(page.getByText('No matching pages in this archive.')).toBeVisible()
  await box.fill(title)
  await expect(page.getByRole('listbox').getByRole('option').first()).toContainText(title)
  await box.press('Enter')
  await expect(page.locator('h1')).toHaveText(title)
  await page.getByRole('button', { name: '7D' }).click()
  const slider = page.getByRole('slider', { name: 'Inspect date' })
  await slider.press('Home')
  await page.getByText('Daily counts', { exact: true }).click()
  const value = await page.locator('.plot tbody tr').first().locator('td').innerText()
  await expect(page.locator('.readouts strong')).toHaveText(value === '—' ? 'No count' : value)
  await page.getByRole('button', { name: /compare with/i }).click()
  await expect(box).toBeFocused()
  await box.press('Escape')
  await expect(box).not.toBeVisible()
  await page.locator('.related').first().click()
  await expect(page.locator('.story h1')).toHaveText(title)
})

test('compare selected pages on a common window; remove one and navigate back', async ({
  page,
}) => {
  await openComparableEdition(page, 2)
  const top = (await page.locator('li .entryTitle b').allTextContents()).slice(0, 2)
  await page.getByRole('link', { name: /compare top two/i }).click()
  await expect(page.locator('.readouts .pair a:first-child')).toHaveText(top)
  await page.getByRole('checkbox').check()
  await expect(page.locator('.axis')).toContainText('100%')
  await page.getByRole('button', { name: 'All', exact: true }).click()
  await page.getByRole('link', { name: `Remove ${top[0]}`, exact: true }).click()
  await expect(page.locator('h1')).toHaveText(top[1])
  await page.goBack()
  await expect(page.locator('.readouts strong')).toHaveCount(2)
})

test('archive travel, replay and retry a failed edition', async ({ page, request }) => {
  const { days } = await (await request.get('/data/manifest.json')).json()
  await page.goto('/')
  await expect(page.getByLabel('Next day')).toBeDisabled()
  if (days.length === 1) {
    await expect(page.getByLabel('Previous day')).toBeDisabled()
    return
  }
  await page.route('**/editions/*.json', (route) => route.abort(), { times: 1 })
  await page.getByLabel('Previous day').click()
  await expect(page).toHaveURL(new RegExp(days.at(-2)))
  await page.getByRole('button', { name: /retry/i }).click()
  await expect(page.locator('.ledger')).toBeVisible()
  await page.getByLabel('Choose archive day').selectOption('0')
  await expect(page.getByLabel('Previous day')).toBeDisabled()
  await page.getByRole('button', { name: /replay/i }).click()
  await expect(page).toHaveURL(new RegExp(days[1]))
  if (days.length > 2) await page.getByRole('button', { name: /pause/i }).click()
})

test('replay keeps the board mounted and scroll stable while paused or loading', async ({
  page,
  request,
}) => {
  const { days } = await (await request.get('/data/manifest.json')).json()
  test.skip(days.length < 3, 'Needs at least three editions')
  await page.goto('/')
  const board = await page.locator('.ledger').elementHandle()
  const control = page.getByRole('button', { name: 'Replay', exact: true })
  await page.mouse.wheel(0, 65)
  await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(20)
  const y = await page.evaluate(() => scrollY)
  await control.click()
  await page.getByRole('button', { name: 'Pause', exact: true }).click()
  await expect(page).toHaveURL(new RegExp(days[0]))
  await expect(page.getByRole('status')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Resume' })).toBeVisible()
  expect(await board!.evaluate((node) => node.isConnected)).toBe(true)
  expect(await page.evaluate(() => scrollY)).toBe(y)
  await page.getByRole('button', { name: /Playback speed/ }).click()
  await page.getByRole('button', { name: 'Resume' }).click()
  await expect(page).toHaveURL(new RegExp(days[1]))
  await page.getByRole('button', { name: 'Pause', exact: true }).click()
  expect(await board!.evaluate((node) => node.isConnected)).toBe(true)
  await page.getByLabel('Surprise me with a different edition').click()
  await expect(page).not.toHaveURL(new RegExp(days[1]))
})

test('AMOLED and white choices survive reload and respect reduced motion', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' })
  await page.goto('/')
  await expect(page.locator('html')).toHaveCSS('background-color', 'rgb(0, 0, 0)')
  await expect(page.locator('.spot-art')).toHaveCSS('animation-name', 'none')
  await page.getByLabel('Switch to light theme').click()
  await page.reload()
  await expect(page.locator('html')).toHaveCSS('background-color', 'rgb(255, 255, 255)')
  await page.getByLabel('Switch to dark theme').click()
  await page.getByRole('link', { name: /Historical rankings/ }).click()
  await expect(page.locator('h1')).toContainText('Historical rankings')
  await expect(page.locator('html')).toHaveCSS('background-color', 'rgb(0, 0, 0)')
  await page.goto('/')
  await expect(page.locator('.headline')).toBeVisible()
  await accessible(page)
})

test('invalid pages offer a recovery path', async ({ page }) => {
  await page.goto('/d/2001-01-01')
  await expect(page.locator('h1')).toHaveText('Not in this archive')
  await page.goto('/a/nonexistent-test-page')
  await expect(page.getByText('Page unavailable')).toBeVisible()
  await page.getByText('Back to the archive').click()
  await expect(page.locator('.headline')).toBeVisible()
})

test('a third page can be added, shared and removed', async ({ page, request }) => {
  const catalog: string[][] = await (await request.get('/data/index.json')).json()
  test.skip(catalog.length < 3, 'Needs three distinct articles')
  await openComparableEdition(page, 3)
  const firstThree = (await page.locator('li .entryTitle b').allTextContents()).slice(0, 3)
  await page.getByRole('link', { name: /compare top two/i }).click()
  await page.getByRole('button', { name: /third page/i }).click()
  const box = page.getByRole('combobox', { name: 'Search article titles' })
  await box.fill(firstThree[2])
  await page.getByRole('listbox').getByRole('option').first().click()
  await page.reload()
  await expect(page.locator('.readouts .pair a:first-child')).toHaveText(firstThree)
  await page.getByRole('link', { name: `Remove ${firstThree[1]}`, exact: true }).click()
  await expect(page.locator('.readouts .pair a:first-child')).toHaveText([
    firstThree[0],
    firstThree[2],
  ])
})
