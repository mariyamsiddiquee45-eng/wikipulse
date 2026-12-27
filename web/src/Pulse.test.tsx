import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it } from 'vitest'
import { AdvanceScores, Watchlist } from './Pulse'
import {
  duration,
  result,
  type Issue,
  type Point,
  type PulsePage,
  type RecordEntry,
} from './pulseData'

afterEach(cleanup)

const entry: RecordEntry = {
  id: 'replay-2024-02-28',
  mode: 'replay',
  issue: '2024-02-28',
  cutoff: '2024-02-27',
  target: '2024-02-29',
  checked: 1,
  picks: 1,
  hits: 0,
  pool: 3,
}

function page(article: string, rank: number | null, actual: number | null): PulsePage {
  const point: Point = { days: 1, expected: 900, lower: 600, upper: 1200, actual }
  return {
    article,
    title: article.replaceAll('_', ' '),
    slug: null,
    history: [200, null, 0],
    forecast: {
      rank,
      growth: null,
      threshold: 1000,
      outlook: [
        { ...point, days: 3, actual: 4000 },
        point,
        { ...point, days: 7, expected: 100, actual: null },
      ],
    },
    sources: [],
    related: [],
    editions: [],
  }
}

it('distinguishes an eligible breakout at threshold from unranked, missing and zero counts', () => {
  expect(result(page('A', 1, 1000))).toBe('Breakout')
  expect(result(page('B', null, 2000))).toBeNull()
  expect(result(page('C', 2, null))).toBe('No count')
  expect(result(page('D', 3, 0))).toBe('Below')
})

it('derives the trend from dated estimates even when subsequent observations go the other way', () => {
  const points = page('A', 1, 100).forecast!.outlook
  points[2].actual = 5000
  expect(duration(points)).toContain('fade')
  points[0].expected = 30
  expect(duration(points)).toContain('rebound')
})

it('opens missed breakouts, keeps UTC gaps and can reach unranked pages via news and related links', async () => {
  const user = userEvent.setup()
  const missed = page('A_&_B', 11, 1000)
  const unranked = page('São_Paulo', null, 4000)
  unranked.forecast = null
  unranked.sources.push({
    day: entry.cutoff,
    publisher: 'Local report',
    title: 'Rain in São Paulo',
    url: 'https://example.org/weather',
    trigger: null,
  })
  missed.related.push({ article: unranked.article, reason: 'Shared news', firstRise: null })
  const issue: Issue = {
    ...entry,
    issuedAt: null,
    metrics: {
      start: entry.cutoff,
      end: entry.cutoff,
      rows: 3,
      positives: 0,
      precision: 0,
      recall: null,
      baselinePrecision: 0,
      horizons: [],
      cross: null,
    },
    pages: [unranked, missed, page('First', 1, 0), page('Pending', 12, null)],
  }
  render(
    <MemoryRouter initialEntries={['/pulse']}>
      <Watchlist issue={issue} entry={entry} />
    </MemoryRouter>,
  )
  expect(screen.getByRole('article')).toHaveAccessibleName('First')
  const slider = screen.getByRole('slider', { name: 'Inspect view history' })
  expect(slider).toHaveAttribute('aria-valuetext', '27 Feb 2024 · 0 views')
  fireEvent.change(slider, { target: { value: '1' } })
  expect(slider).toHaveAttribute('aria-valuetext', '26 Feb 2024 · No count')
  expect(screen.getByRole('table')).toHaveTextContent('29 Feb 2024')
  expect(screen.getByRole('table')).toHaveTextContent('6 Mar 2024')
  await user.click(screen.getByRole('button', { name: /1 missed breakout/ }))
  const watchlist = within(screen.getByRole('region', { name: 'Watchlist pages' }))
  const candidate = watchlist.getByRole('link', { name: /A & B/ })
  expect(candidate).toHaveAttribute('href', '/pulse?issue=replay-2024-02-28&article=A_%26_B')
  await user.click(candidate)
  expect(screen.getByRole('article')).toHaveAccessibleName('A & B')
  await user.click(screen.getByRole('link', { name: /São Paulo/ }))
  expect(screen.getByRole('article')).toHaveAccessibleName('São Paulo')
  expect(screen.getByText(/No forecast available/)).toBeVisible()
  expect(screen.getByRole('link', { name: /Rain in/ })).toHaveAttribute(
    'href',
    'https://example.org/weather',
  )
  await user.selectOptions(watchlist.getByRole('combobox'), 'News')
  expect(watchlist.getByRole('link')).toHaveTextContent('São Paulo')
  await user.type(watchlist.getByRole('searchbox'), 'pend')
  expect(watchlist.getByRole('link')).toHaveTextContent('No count')
})

it('keeps missed breakouts and count forecasts visible on a no-pick day', async () => {
  const user = userEvent.setup()
  const none = { ...entry, checked: 0, hits: null, picks: 0, pool: 1, missed: 1, unresolved: 0 }
  const first = page('First', 1, 1800)
  first.forecast!.picked = false
  const issue: Issue = { ...none, issuedAt: null, metrics: null, pages: [first] }
  render(
    <MemoryRouter>
      <Watchlist issue={issue} entry={none} />
    </MemoryRouter>,
  )
  expect(screen.getByLabelText('Show pages')).toHaveValue('All')
  expect(screen.getByText('No breakout picks')).toBeVisible()
  expect(screen.getByRole('table')).toHaveTextContent('1,800')
  await user.click(screen.getByRole('button', { name: /1 missed breakout/ }))
  expect(
    within(screen.getByRole('region', { name: 'Watchlist pages' })).getByRole('link'),
  ).toHaveTextContent('First')
})

it('pools paired advance errors without counting replays or pending estimates', () => {
  const issued: RecordEntry = {
    ...entry,
    mode: 'issued',
    id: 'issued-2024-02-28',
    advance: {
      fastChecked: 1,
      fastHits: 0,
      horizons: [{ days: 1, rows: 1, error: 40, copyError: 100, covered: 0 }],
    },
  }
  const next: RecordEntry = {
    ...issued,
    id: 'issued-2024-02-29',
    advance: {
      fastChecked: 1,
      fastHits: 1,
      horizons: [{ days: 1, rows: 3, error: 40, copyError: 60, covered: 3 }],
    },
  }
  render(<AdvanceScores records={[issued, next, { ...entry, advance: next.advance }]} />)
  const rows = screen.getAllByRole('row')
  expect(
    within(rows[1]!)
      .getAllByRole('cell')
      .map((c) => c.textContent),
  ).toEqual(['4', '20', '40', '75%'])
  expect(rows[2]).toHaveTextContent('—')
})
