import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it } from 'vitest'
import { Scorecard } from './Accuracy'
import type { RecordEntry } from './pulseData'

afterEach(cleanup)

const first: RecordEntry = {
  id: 'issued-2026-01-01',
  mode: 'issued',
  issue: '2026-01-01',
  cutoff: '2025-12-31',
  target: '2026-01-02',
  model: 'older',
  hits: 1,
  checked: 2,
  picks: 2,
  pool: 5,
  missed: 1,
  unresolved: 0,
  advance: {
    fastHits: 0,
    fastChecked: 2,
    horizons: [{ days: 1, rows: 4, error: 100, copyError: 200, covered: 3 }],
  },
}

it('excludes replays and late issues and retains skipped days and failures', () => {
  const next: RecordEntry = {
    ...first,
    model: 'newer',
    id: 'issued-2026-01-05',
    issue: '2026-01-05',
    target: '2026-01-06',
    cutoff: '2026-01-04',
    picks: 0,
    checked: 0,
    hits: null,
    unresolved: 5,
    missed: 0,
    advance: {
      fastHits: 0,
      fastChecked: 0,
      horizons: [{ days: 1, rows: 0, error: 0, copyError: 0, covered: 0 }],
    },
  }
  render(
    <MemoryRouter>
      <Scorecard
        records={[
          { ...first, mode: 'replay', hits: 50 },
          { ...first, id: 'issued-2026-01-03', issue: '2026-01-03', advance: null },
          first,
          next,
        ]}
      />
    </MemoryRouter>,
  )
  expect(screen.getByRole('progressbar')).toHaveValue(2)
  expect(screen.getByText(/2 skipped UTC days/)).toBeVisible()
  expect(screen.getByText(/1 late or unverified/)).toBeVisible()
  expect(screen.getByText('50% less error')).toBeVisible()
  expect(screen.getByText('No picks')).toBeVisible()
  expect(screen.getByText(/1 of 2 checked picks/)).toBeVisible()
  expect(screen.getByText('5 Jan 2026')).toHaveAttribute('href', '/pulse?issue=issued-2026-01-05')
})
