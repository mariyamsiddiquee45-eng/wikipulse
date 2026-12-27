import { cleanup, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it } from 'vitest'
import type { Manifest } from './data/types'
import type { RecordEntry } from './pulseData'
import { StatusView } from './Status'
import type { TimelineIndex } from './timelineData'

afterEach(cleanup)

const manifest: Manifest = {
  schema_version: 1,
  generated_at: '2026-12-25T00:00:00Z',
  data_through: '2026-12-25',
  first_day: '2026-12-24',
  last_day: '2026-12-25',
  days: ['2026-12-24', '2026-12-25'],
  counts: { days: 2 },
  files: [],
}

const timeline: TimelineIndex = {
  days: ['2007-12-09', '2015-06-30', '2015-07-01', '2026-12-25', '2026-12-26'],
  gaps: ['2008-01-01', '2015-07-02', '2026-12-27'],
}

function record(overrides: Partial<RecordEntry>): RecordEntry {
  return {
    id: 'issued-2026-12-20',
    mode: 'issued',
    issue: '2026-12-20',
    cutoff: '2026-12-19',
    target: '2026-12-21',
    issuedAt: '2026-12-20T18:00:00Z',
    hits: 1,
    checked: 2,
    picks: 2,
    pool: 5,
    missed: 0,
    unresolved: 0,
    advance: {
      fastHits: 0,
      fastChecked: 0,
      horizons: [{ days: 1, rows: 4, error: 10, copyError: 20, covered: 3 }],
    },
    ...overrides,
  }
}

function open(now: string, records: RecordEntry[] = []) {
  return render(
    <MemoryRouter>
      <StatusView manifest={manifest} timeline={timeline} pulse={records} now={now} />
    </MemoryRouter>,
  )
}

function fact(label: string) {
  const term = screen.getByText(label)
  const parent = term.closest('div')
  if (!parent) throw new Error(`Missing fact container for ${label}`)
  return within(parent)
}

it('separates retry gaps from unimported days and shifts coverage at the UTC day boundary', () => {
  const { rerender } = open('2026-12-26T00:05:00Z')
  expect(screen.getByRole('heading', { level: 1, name: 'Data status' })).toBeVisible()
  const allAccessRegion = screen.getByRole('region', { name: 'All-access' })
  const desktopRegion = screen.getByRole('region', { name: 'Desktop' })
  const allAccess = within(allAccessRegion)
  const desktop = within(desktopRegion)
  expect(allAccess.getByRole('progressbar', { name: 'All-access coverage' })).toHaveValue(2)
  expect(allAccess.getByRole('progressbar', { name: 'All-access coverage' })).toHaveAttribute(
    'max',
    '4196',
  )
  expect(allAccessRegion).toHaveTextContent('2 of 4,196 eligible days')
  expect(allAccessRegion).toHaveTextContent('1 retry gap')
  expect(allAccessRegion).toHaveTextContent('4,193 not yet imported')
  expect(desktop.getByRole('progressbar', { name: 'Desktop coverage' })).toHaveValue(2)
  expect(desktop.getByRole('progressbar', { name: 'Desktop coverage' })).toHaveAttribute(
    'max',
    '2761',
  )
  expect(desktopRegion).toHaveTextContent('2 of 2,761 eligible days')
  expect(desktopRegion).toHaveTextContent('1 retry gap')
  expect(desktopRegion).toHaveTextContent('2,758 not yet imported')

  rerender(
    <MemoryRouter>
      <StatusView manifest={manifest} timeline={timeline} pulse={[]} now="2026-12-27T00:00:00Z" />
    </MemoryRouter>,
  )
  const nextAllAccessRegion = screen.getByRole('region', { name: 'All-access' })
  const nextAllAccess = within(nextAllAccessRegion)
  expect(nextAllAccess.getByRole('progressbar', { name: 'All-access coverage' })).toHaveValue(3)
  expect(nextAllAccess.getByRole('progressbar', { name: 'All-access coverage' })).toHaveAttribute(
    'max',
    '4197',
  )
  expect(nextAllAccessRegion).toHaveTextContent('3 of 4,197 eligible days')
  expect(nextAllAccessRegion).toHaveTextContent('1 retry gap')
})

it('uses UTC freshness allowances and banners future and stale watermarks', () => {
  const staleManifest: Manifest = { ...manifest, data_through: '2026-12-24' }
  const { rerender } = render(
    <MemoryRouter>
      <StatusView manifest={staleManifest} timeline={timeline} now="2026-12-26T00:05:00Z" />
    </MemoryRouter>,
  )
  expect(screen.getByText('Updated 2 days ago')).toBeVisible()
  expect(screen.getByText('Fresh')).toBeVisible()
  expect(screen.queryByText('Stale data.')).toBeNull()

  rerender(
    <MemoryRouter>
      <StatusView manifest={staleManifest} timeline={timeline} now="2026-12-27T00:00:00Z" />
    </MemoryRouter>,
  )
  expect(screen.getByText('Updated 3 days ago')).toBeVisible()
  expect(screen.getByText('Stale')).toBeVisible()
  expect(screen.getByText('Stale data.')).toBeVisible()
  expect(screen.getByText(/2 days behind yesterday/)).toBeVisible()

  rerender(
    <MemoryRouter>
      <StatusView
        manifest={{ ...manifest, data_through: '2026-12-27' }}
        timeline={timeline}
        now="2026-12-26T23:59:00Z"
      />
    </MemoryRouter>,
  )
  expect(screen.getByText('Future data.')).toBeVisible()
  expect(screen.getByText('Dated 1 day in the future')).toBeVisible()
})

it('shows only eligible issued predictions and counts pending and skipped days', () => {
  const records = [
    record({}),
    record({
      id: 'issued-2026-12-22',
      issue: '2026-12-22',
      target: '2026-12-23',
      issuedAt: undefined,
    }),
    record({
      id: 'replay-2026-12-28',
      mode: 'replay',
      issue: '2026-12-28',
      cutoff: '2026-12-27',
      target: '2026-12-29',
      issuedAt: undefined,
      picks: 9,
      checked: 9,
      hits: 9,
    }),
    record({
      id: 'issued-2026-12-23',
      issue: '2026-12-23',
      cutoff: '2026-12-22',
      target: '2026-12-24',
      issuedAt: '2026-12-24T00:05:00Z',
      picks: 4,
      checked: 0,
      hits: null,
    }),
    record({
      id: 'issued-2026-12-24',
      issue: '2026-12-24',
      cutoff: '2026-12-23',
      target: '2026-12-25',
      issuedAt: '2026-12-24T19:30:00Z',
      picks: 2,
      checked: 0,
      hits: null,
      advance: {
        fastHits: 0,
        fastChecked: 0,
        horizons: [{ days: 1, rows: 0, error: 0, copyError: 0, covered: 0 }],
      },
    }),
  ]
  open('2026-12-26T00:05:00Z', records)
  const predictions = within(screen.getByRole('region', { name: 'Predictions' }))
  expect(fact('Newest issued prediction').getByText('24 Dec 2026')).toBeVisible()
  expect(fact('Newest issued prediction').getByText(/Issued 19:30 UTC/)).toBeVisible()
  expect(fact('Newest actual scored date').getByText('21 Dec 2026')).toBeVisible()
  expect(fact('Missing recommended results').getByText('2')).toBeVisible()
  expect(fact('Skipped issue days').getByText('3')).toBeVisible()
  expect(predictions.queryByText(/28 Dec 2026/)).toBeNull()
  expect(predictions.getByText(/Replays and late or unverified issues never count/)).toBeVisible()
})

it('links to the historical, accuracy and watchlist pages', () => {
  open('2026-12-26T00:05:00Z')
  expect(screen.getByRole('link', { name: 'Historical rankings' })).toHaveAttribute(
    'href',
    '/history',
  )
  expect(screen.getByRole('link', { name: 'Forecast accuracy' })).toHaveAttribute(
    'href',
    '/accuracy',
  )
  expect(screen.getByRole('link', { name: 'Watchlist' })).toHaveAttribute('href', '/pulse')
})
