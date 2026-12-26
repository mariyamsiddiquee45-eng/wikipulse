import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import {
  dateName,
  fmt,
  gain,
  matching,
  multiple,
  offset,
  pathFor,
  slugOK,
  useEdition,
  useFollowup,
  useHistories,
  useIndex,
  type IndexEntry,
  type Page,
} from './edition'

afterEach(() => vi.unstubAllGlobals())
it('distinguishes no baseline from a real zero and never shows an infinite ratio', () => {
  const page: Page = {
    slug: 'a',
    title: 'A',
    id: '1',
    topic: 'Other',
    views: 2400,
    usual: null,
    shape: 'Flash',
    linked: true,
    series: [],
  }
  expect(gain(page)).toBe(0)
  expect(gain({ ...page, usual: 0 })).toBe(2400)
  expect(multiple({ ...page, usual: 0 })).toBe('—')
  expect(multiple({ ...page, usual: 800 })).toBe('3×')
  expect(fmt(2400)).toBe('2,400')
})
it('keeps gaps out of the path even next to a true zero', () => {
  expect(pathFor([1, null, 0, 2], 30, 10, 2)).toBe('M0 5M20 10L30 0')
  expect(pathFor([null], 1, 1, 0)).toBe('')
})
it('ranks exact titles above prefixes and matches diacritics and punctuation', () => {
  const rows: IndexEntry[] = [
    ['1', 'The São Paulo story', 'Film'],
    ['2', 'São Paulo FC', 'Sport'],
    ['3', 'São Paulo', 'Places'],
  ]
  expect(matching(rows, 'sao-paulo').map(([s]) => s)).toEqual(['3', '2', '1'])
  expect(matching(rows, '!')).toEqual([])
  expect(slugOK('../articles')).toBe(false)
  expect(slugOK('go-go')).toBe(true)
})
it('rolls UTC dates through leap day', () => {
  expect(dateName(offset('2024-03-01', -1))).toBe('29 Feb 2024')
})
it('recovers an edition after a failed request, without leaking the old selection', async () => {
  const fetcher = vi
    .fn()
    .mockRejectedValueOnce(new TypeError('offline'))
    .mockResolvedValueOnce(Response.json({ day: '2026-01-01', articles: [] }))
    .mockResolvedValueOnce(Response.json({ day: '2026-01-02', articles: [] }))
  vi.stubGlobal('fetch', fetcher)
  const { result, rerender } = renderHook((day) => useEdition(day), { initialProps: '2026-01-01' })
  await waitFor(() => expect(result.current.error).toBeTruthy())
  act(() => result.current.retry())
  await waitFor(() => expect(result.current.data?.day).toBe('2026-01-01'))
  rerender('2026-01-02')
  expect(result.current.data).toBeUndefined()
  await waitFor(() => expect(result.current.data?.day).toBe('2026-01-02'))
})
it('preserves the requested comparison order and can inspect the follow-up independently', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string) =>
      Response.json(
        path.endsWith('index.json')
          ? [['beta', 'Beta', 'Other']]
          : path.includes('/after/')
            ? [{ actual: 7 }]
            : { slug: path.split('/').at(-1)?.split('.')[0] },
      ),
    ),
  )
  const { result } = renderHook(() => ({
    series: useHistories(['beta', 'alpha']),
    after: useFollowup('beta'),
    index: useIndex(),
  }))
  await waitFor(() =>
    expect(result.current.series.data?.map((d) => d.slug)).toEqual(['beta', 'alpha']),
  )
  expect(result.current.after.data?.[0].actual).toBe(7)
  expect(result.current.index.data?.[0][1]).toBe('Beta')
})
