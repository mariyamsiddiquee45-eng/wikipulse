type Dated = {
  id: string
  mode: 'replay' | 'issued'
  issue: string
  cutoff: string
  target: string
}

export type RecordEntry = Dated & {
  model?: string
  issuedAt?: string
  originalSha256?: string
  hits: number | null
  checked: number
  picks: number
  pool: number
  missed?: number
  unresolved?: number
  advance?: {
    fastHits: number
    fastChecked: number
    horizons: {
      days: number
      rows: number
      error: number
      copyError: number
      covered: number
    }[]
  } | null
}

export type Point = {
  days: 1 | 3 | 7
  expected: number
  lower: number
  upper: number
  actual: number | null
}

export type Forecast = {
  picked?: boolean
  signals?: Partial<Record<'news' | 'event' | 'fixture' | 'release', string>>
  rank: number | null
  threshold: number
  growth: number | null
  outlook: Point[]
}

export type PulsePage = {
  article: string
  title: string
  slug: string | null
  history: (number | null)[]
  forecast: Forecast | null
  editions: {
    language: string
    title: string
    url: string
    series: (number | null)[]
    firstRise: string | null
    edits: number | null
  }[]
  sources: {
    title: string
    url: string
    day: string
    publisher: string
    trigger: string | null
  }[]
  related: { article: string; reason: string; firstRise: string | null }[]
}

export type Benchmark = {
  selective?: boolean
  rosterSince?: string | null
  start: string
  end: string
  rows: number
  positives: number
  precision: number | null
  recall: number | null
  baselinePrecision: number | null
  horizons: {
    days: number
    rows: number
    mae: number
    baselineMae: number
    seasonalMae: number
    coverage: number
  }[]
  cross: { rows: number; withMae: number; withoutMae: number } | null
}

export type Issue = Dated & {
  issuedAt: string | null
  metrics: Benchmark | null
  pages: PulsePage[]
}

/** Only ranked pages are eligible for a new breakout. Zero views is a checked result. */
export function result(page: PulsePage) {
  const f = page.forecast
  if (!f || f.rank === null) return null
  const actual = f.outlook.find((p) => p.days === 1)?.actual
  if (actual == null) return 'No count'
  return actual >= f.threshold ? 'Breakout' : 'Below'
}

/** Compare estimates from one issue, never the counts that arrived later. */
export function duration(points: Point[]) {
  const first = points.find((p) => p.days === 1)?.expected
  const mid = points.find((p) => p.days === 3)?.expected
  const last = points.find((p) => p.days === 7)?.expected
  if (first == null || mid == null || last == null) return 'Not enough estimates to see a trend.'
  if (mid < first * 0.9 && last > mid * 1.1) return 'A dip on day 3, then a rebound by day 7.'
  if (mid > first * 1.1 && last < mid * 0.9) return 'A peak on day 3, then a drop by day 7.'
  if (last < first * 0.9) return 'Interest looks likely to fade by day 7.'
  if (last > first * 1.1) return 'Interest looks likely to grow by day 7.'
  return 'Day 7 looks steady, within 10% of day 1.'
}

/** Keep the issue in shared links even when it was initially the default. */
export function pulseLink(id: string, article?: string) {
  const params = new URLSearchParams({ issue: id })
  if (article) params.set('article', article)
  return `/pulse?${params}`
}
