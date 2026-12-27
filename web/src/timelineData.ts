export const FIRST_DAY = '2007-12-09'
export const FIRST_ALL_ACCESS = '2015-07-01'
export type TimelineIndex = { days: string[]; gaps: string[] }
export type Ranking = {
  article: string
  rank: number
  views: number
  history?: (number | null)[]
}
export type Rankings = {
  day: string
  source: 'desktop' | 'api'
  hours: number
  articles: Ranking[]
}

/** Accept canonical UTC dates only, including when used as a file stem. */
export function isDay(value: unknown): value is string {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false
  const time = Date.parse(value)
  return Number.isFinite(time) && new Date(time).toISOString().startsWith(value)
}

function orderedDates(value: unknown): value is string[] {
  return (
    Array.isArray(value) &&
    value.every((d, i) => isDay(d) && d >= FIRST_DAY && (!i || d > value[i - 1]))
  )
}

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** Validate the whole index before any listed day can be opened. */
export function timelineIndex(value: unknown): TimelineIndex {
  if (
    !record(value) ||
    Object.keys(value).length !== 2 ||
    !orderedDates(value.days) ||
    !orderedDates(value.gaps)
  )
    throw new Error('Invalid timeline index')
  const { days, gaps } = value
  let i = 0
  for (const gap of gaps) {
    while (days[i] < gap) i++
    if (days[i] === gap) throw new Error(`Timeline day also listed as a gap: ${gap}`)
  }
  return { days, gaps }
}

function count(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
}

function ranking(value: unknown, modern: boolean): value is Ranking {
  if (!record(value)) return false
  const { article, rank, views, history } = value
  return (
    Object.keys(value).length === (history === undefined ? 3 : 4) &&
    typeof article === 'string' &&
    article.trim() !== '' &&
    !/\p{Cs}/u.test(article) &&
    count(rank) &&
    rank > 0 &&
    count(views) &&
    (history === undefined ||
      (modern &&
        Array.isArray(history) &&
        history.length === 28 &&
        history.every((n) => n === null || count(n))))
  )
}

/** Reject mixed eras and unexpected fields before publishing or displaying a day. */
export function timelineDay(value: unknown, day: string): Rankings {
  const modern = day >= FIRST_ALL_ACCESS
  const source = modern ? 'api' : 'desktop'
  if (
    !record(value) ||
    Object.keys(value).length !== 4 ||
    value.day !== day ||
    value.source !== source ||
    !count(value.hours) ||
    value.hours < (modern ? 24 : 1) ||
    value.hours > 24 ||
    !Array.isArray(value.articles) ||
    value.articles.length > 1000
  )
    throw new Error(`Invalid timeline day: ${day}`)
  const seen = new Set<string>()
  let rank = 0
  for (const item of value.articles) {
    if (!ranking(item, modern) || item.rank < rank || seen.has(item.article))
      throw new Error(`Invalid timeline ranking: ${day}`)
    seen.add(item.article)
    rank = item.rank
  }
  return { day, source, hours: value.hours, articles: value.articles }
}
