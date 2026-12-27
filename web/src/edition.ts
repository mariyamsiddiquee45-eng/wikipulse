import { useEffect, useState } from 'react'
import type { Day, Article } from './data/types'
import { fetchJson, getArticle } from './data/client'

export type Page = {
  slug: string
  title: string
  id: string
  topic: string
  views: number
  usual: number | null
  shape: string
  linked: boolean
  series: (number | null)[]
  description?: string
  entity?: string
  context?: Day['events'][number]['members'][number]['context']
  calendar?: { period: string; url: string }
}
export type Edition = { day: string; articles: Page[] }
export type Summary = { day: string; count: number; excess: number }
export type IndexEntry = [slug: string, title: string, topic: string]
declare global {
  interface Window {
    __EDITION__?: {
      editions: Summary[]
      count: number
      latest: Edition | null
      followups: string[]
      pulse?: boolean
      comparison?: boolean
      league?: boolean
      candidateLimit?: number
    }
  }
}
export const archive = window.__EDITION__
export const DAY = 86400000
const numbers = new Intl.NumberFormat('en-US')
const compact = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 })
const long = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  timeZone: 'UTC',
})
export const fmt = (v: number) => numbers.format(Math.round(v))
export const short = (v: number) => compact.format(v)
export const dateName = (d: string) => long.format(Date.parse(d))
export const offset = (day: string, n: number) =>
  new Date(Date.parse(day) + n * DAY).toISOString().slice(0, 10)
export const gain = (p: Page) => Math.max(0, p.views - (p.usual ?? p.views))
export const factor = (p: Page) => (p.usual && p.usual > 0 ? p.views / p.usual : 0)
export const multiple = (p: Page) => (factor(p) ? `${short(factor(p))}×` : '—')
export const slugOK = (s: string) => /^[a-z0-9-]+$/.test(s)
export const keyText = (s: string) =>
  s
    .normalize('NFD')
    .replace(/\p{M}/gu, '')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim()
export function matching(entries: IndexEntry[], query: string) {
  const words = keyText(query)
  if (!words) return []
  const beginning: IndexEntry[] = []
  const rest: IndexEntry[] = []
  for (const entry of entries) {
    const title = keyText(entry[1])
    if (title === words) beginning.unshift(entry)
    else if (title.startsWith(words)) beginning.push(entry)
    else if (title.includes(words) && rest.length < 12) rest.push(entry)
  }
  return [...beginning, ...rest].slice(0, 12)
}
export function pathFor(values: (number | null)[], w: number, h: number, max: number) {
  let line = ''
  let drawing = false
  for (const [i, value] of values.entries()) {
    if (value === null) {
      drawing = false
      continue
    }
    const x = (i * w) / Math.max(1, values.length - 1)
    const y = h - (value * h) / Math.max(max, 1)
    line += `${drawing ? 'L' : 'M'}${+x.toFixed(2)} ${+y.toFixed(2)}`
    drawing = true
  }
  return line
}

type Remote<T> = { data?: T; error?: string; retry: () => void }
export function useFile<T>(
  key: string,
  load: (key: string, signal: AbortSignal) => Promise<T>,
  initial?: T,
): Remote<T> {
  const [request, setRequest] = useState(0)
  const [state, setState] = useState<{ key: string; data?: T; error?: string }>({ key })
  useEffect(() => {
    if (initial || !key) return
    const controller = new AbortController()
    load(key, controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setState({ key, data })
      },
      () => {
        if (!controller.signal.aborted) setState({ key, error: 'Could not load these records.' })
      },
    )
    return () => controller.abort()
  }, [load, key, request, initial])
  return {
    data: initial ?? (key === state.key ? state.data : undefined),
    error: state.key === key ? state.error : undefined,
    retry: () => {
      setState({ key })
      setRequest((n) => n + 1)
    },
  }
}
// One look-ahead only. A speculative failure must not poison a reader's retry.
let upcoming: { day: string; request: Promise<Edition> } | undefined
const loadDay = (day: string, signal?: AbortSignal) =>
  fetchJson<Edition>(`editions/${day}.json`, signal)
export function primeEdition(day: string) {
  if (upcoming?.day === day || archive?.latest?.day === day) return
  const request = loadDay(day)
  upcoming = { day, request }
  request.catch(() => {
    if (upcoming?.request === request) upcoming = undefined
  })
}
const lookup = (day: string, signal: AbortSignal) => {
  if (upcoming?.day !== day) return loadDay(day, signal)
  const { request } = upcoming
  upcoming = undefined
  return request
}
export function useEdition(day: string) {
  return useFile(day, lookup, archive?.latest?.day === day ? archive.latest : undefined)
}
export function useIndex() {
  return useFile('index.json', fetchJson<IndexEntry[]>)
}
async function histories(slugs: string, signal: AbortSignal): Promise<Article[]> {
  return Promise.all(slugs.split(',').map((s) => getArticle(s, signal)))
}
export function useHistories(slugs: string[]) {
  return useFile(slugs.join(','), histories)
}
type Followup = { day: string; actual: number; expected: number; lower: number; upper: number }
export function useFollowup(slug: string) {
  return useFile(`after/${slug}.json`, fetchJson<Followup[]>)
}
