import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import History from './History'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const legacy = '2015-06-30'
const modern = '2015-07-03'
const gap = '2015-07-01'
const item = { article: 'São_Paulo_&_Rio', rank: 4, views: 1234 }
const old = { day: legacy, hours: 17, source: 'desktop', articles: [item] }
const history = [0, null, 5, ...Array<null>(25).fill(null)]
const recent = { day: modern, hours: 24, source: 'api', articles: [{ ...item, history }] }

function open(records: Record<string, unknown>, route = '/history') {
  const fetch = vi.fn(async (path: string) => {
    const doc = records[path]
    return doc ? Response.json(doc) : new Response(null, { status: 404 })
  })
  vi.stubGlobal('fetch', fetch)
  render(
    <MemoryRouter initialEntries={[route]}>
      <History />
    </MemoryRouter>,
  )
  return fetch
}

it('loads just the newest day, preserves zeroes, holes and actual ranks, and steps between eras', async () => {
  const user = userEvent.setup()
  const fetch = open({
    '/data/timeline/index.json': { days: [legacy, modern], gaps: [gap] },
    [`/data/timeline/${legacy}.json`]: old,
    [`/data/timeline/${modern}.json`]: recent,
  })
  const table = within(await screen.findByRole('table'))
  expect(fetch.mock.calls.map(([path]) => path)).toEqual([
    '/data/timeline/index.json',
    `/data/timeline/${modern}.json`,
  ])
  expect(table.getByRole('link', { name: 'São Paulo & Rio' })).toHaveAttribute(
    'href',
    'https://en.wikipedia.org/wiki/S%C3%A3o_Paulo_%26_Rio',
  )
  expect(table.getByText('4')).toBeVisible()
  expect(table.getByText('1,234')).toBeVisible()
  expect(table.getByRole('img', { name: /0, missing, 5, missing/ })).toBeVisible()
  expect(table.getByText('Median 2.5 · 2/28 days')).toBeVisible()
  expect(screen.getByRole('button', { name: /Next available/ })).toBeDisabled()
  await user.click(screen.getByRole('button', { name: /Previous available/ }))
  expect(await screen.findByText(/17 of 24 hours/)).toBeVisible()
  expect(screen.getByText(/not comparable/)).toBeVisible()
  expect(screen.queryByRole('img')).toBeNull()
  expect(screen.getByRole('button', { name: /Previous available/ })).toBeDisabled()
  await user.click(screen.getByRole('button', { name: /Next available/ }))
  expect(await screen.findByText(/All-access pageviews/)).toBeVisible()
})

it('separates failed attempts from untouched dates and never fetches either as a day', async () => {
  const user = userEvent.setup()
  const fetch = open(
    {
      '/data/timeline/index.json': { days: [legacy, modern], gaps: [gap] },
      [`/data/timeline/${modern}.json`]: recent,
    },
    `/history?day=${gap}`,
  )
  expect(await screen.findByText(/Gap: collection was attempted/)).toBeVisible()
  const input = screen.getByLabelText('Choose ranking date')
  expect(input).toHaveValue(gap)
  fireEvent.change(input, { target: { value: '2015-07-02' } })
  expect(await screen.findByText(/have not been collected/)).toBeVisible()
  expect(fetch).toHaveBeenCalledTimes(1)
  await user.click(screen.getByRole('button', { name: /Next available/ }))
  expect(await screen.findByRole('table')).toHaveAccessibleName(/3 Jul 2015/)
})

it('shows coverage and the last failed date even before any download succeeds', async () => {
  open({ '/data/timeline/index.json': { days: [], gaps: [gap] } })
  expect(await screen.findByText(/Gap: collection was attempted/)).toBeVisible()
  expect(screen.getByRole('region', { name: 'All access' })).toHaveTextContent('1 gap')
  expect(screen.getByRole('button', { name: /Next available/ })).toBeDisabled()
})

it('treats missing fixture data as an empty archive, with a way back', async () => {
  open({})
  expect(await screen.findByText(/No historical rankings/)).toBeVisible()
  expect(screen.getByRole('link', { name: /Daily edition/ })).toHaveAttribute('href', '/')
})

it('rejects unsafe deep links and lets readers retry a mismatched date', async () => {
  const user = userEvent.setup()
  const records: Record<string, unknown> = {
    '/data/timeline/index.json': { days: [modern], gaps: [] },
    [`/data/timeline/${modern}.json`]: old,
  }
  const fetch = open(records, '/history?day=..%2Fprivate')
  await user.click(await screen.findByRole('link', { name: 'Open the latest rankings' }))
  const retry = await screen.findByRole('button', { name: /Retry/ })
  expect(screen.queryByRole('table')).toBeNull()
  expect(fetch.mock.calls.map(([path]) => path)).toEqual([
    '/data/timeline/index.json',
    `/data/timeline/${modern}.json`,
  ])
  records[`/data/timeline/${modern}.json`] = recent
  await user.click(retry)
  expect(await screen.findByRole('table')).toHaveAccessibleName(/3 Jul 2015/)
})
