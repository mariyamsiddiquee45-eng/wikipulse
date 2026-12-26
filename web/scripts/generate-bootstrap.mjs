import { createHash } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { resolve, join } from 'node:path'
import { stageComparison } from './stage-comparison.mjs'
import { stageOriginal } from './stage-original.mjs'
import { stageTimeline } from './stage-timeline.mjs'

const root = resolve(import.meta.dirname, '../..')
const data = join(root, 'web/public/data')
const local = resolve(process.env.WIKIPULSE_DATA_DIR || join(root, 'data'))
const read = (path) => JSON.parse(readFileSync(path, 'utf8'))
const write = (path, doc) => writeFileSync(join(data, path), JSON.stringify(doc))
const manifest = read(join(data, 'manifest.json'))
const terms = Object.entries(read(join(root, 'pipeline/src/wikipulse/subjects.json'))).map(
  ([label, pattern]) => [label, new RegExp(`\\b(?:${pattern})\\b`, 'iu')],
)
const archive =
  process.env.WIKIPULSE_USE_FIXTURES !== '1' && process.env.WIKIPULSE_REQUIRE_EXPORT !== '1'
const entityFile = join(local, 'lab/entities.json')
const entities = archive && existsSync(entityFile) ? read(entityFile) : {}
const notes = join(local, 'reports/label-research/ai-proposals.jsonl')
const calendar = new Map()
if (archive && existsSync(notes)) {
  for (const line of readFileSync(notes, 'utf8').split('\n')) {
    if (!line.trim()) continue
    const note = JSON.parse(line)
    if (note.calendar?.url?.startsWith('https://') && note.pattern !== 'unknown') {
      calendar.set(`${note.article}:${note.day}`, {
        period: note.patternTitle,
        url: note.calendar.url,
      })
    }
  }
}
const pages = new Map()
const slugs = new Map()
const followFile = join(local, 'reports/lab/forward/followup.json')
const follow = archive && existsSync(followFile) ? read(followFile) : null
const followups = []
if (follow?.selection_through === manifest.last_day)
  mkdirSync(join(data, 'after'), { recursive: true })
const search = []
for (const record of manifest.files) {
  if (!record.path.startsWith('articles/')) continue
  const { article, history, slug, title, description, spikes } = read(join(data, record.path))
  slugs.set(article, slug)
  const entity = entities[article]
  const label = description || entity?.description || ''
  const topic =
    terms.find(([, regex]) => regex.test(label))?.[0] ??
    terms.find(([, regex]) => regex.test(title))?.[0] ??
    'Other'
  const values = new Map(history.map((r) => [Date.parse(r.d), r.v]))
  pages.set(slug, {
    values,
    topic,
    label,
    id: entity?.id,
    rises: new Set(spikes.map((s) => s.day)),
  })
  if (follow?.selection_through === manifest.last_day && Object.hasOwn(follow.pages, article)) {
    write(`after/${slug}.json`, follow.pages[article])
    followups.push(slug)
  }
  search.push([slug, title, topic])
}
mkdirSync(join(data, 'editions'), { recursive: true })
write('index.json', search)
const editions = []
let latest = null
for (const day of manifest.days) {
  const { events } = read(join(data, 'days', `${day}.json`))
  const stamp = Date.parse(day)
  const yesterday = new Date(stamp - 86400000).toISOString().slice(0, 10)
  const articles = []
  for (const event of events) {
    for (const m of event.members) {
      const page = pages.get(m.slug)
      const series = Array.from(
        { length: 28 },
        (_, i) => page?.values.get(stamp - (27 - i) * 86400000) ?? null,
      )
      series[27] = m.views
      const subject = page?.topic ?? 'Other'
      const topic =
        subject !== 'Other'
          ? subject
          : ({
              'Sports news or result': 'Sport',
              'Holiday or anniversary': 'Culture',
              'TV, streaming or interview': 'Film & TV',
            }[m.context?.trigger] ?? subject)
      articles.push({
        slug: m.slug,
        title: m.title,
        id: event.id,
        topic,
        views: m.views,
        usual: m.baseline,
        shape: page?.rises.has(yesterday)
          ? 'Also rose yesterday'
          : m.type === 'Recurring'
            ? 'Repeated peaks'
            : m.type,
        description: page?.label,
        linked: !!page,
        series,
        context: m.context,
        calendar: calendar.get(`${m.article}:${day}`),
        entity: page?.id,
      })
    }
  }
  const excess = articles.reduce(
    (total, p) => total + Math.max(0, p.views - (p.usual ?? p.views)),
    0,
  )
  const edition = { day, articles }
  editions.push({ day, count: articles.length, excess: Math.round(excess) })
  write(`editions/${day}.json`, edition)
  if (day === manifest.last_day) latest = edition
}
// The forecast ledger and collector caches are private. Only validated projections ship.
const pulseDir = join(local, 'pulse/public')
const pulseIndex = join(pulseDir, 'index.json')
const issues =
  process.env.WIKIPULSE_USE_FIXTURES !== '1' && existsSync(pulseIndex) ? read(pulseIndex) : []
if (issues.length) {
  mkdirSync(join(data, 'pulse'), { recursive: true })
  for (const issue of issues) {
    if (!/^(issued|replay)-\d{4}-\d{2}-\d{2}$/.test(issue.id))
      throw new Error('Invalid watchlist id')
    const raw = readFileSync(join(pulseDir, `${issue.id}.json`))
    if (createHash('sha256').update(raw).digest('hex') !== issue.sha256)
      throw new Error(`Damaged watchlist: ${issue.id}`)
    const doc = JSON.parse(raw)
    if (doc.id !== issue.id || doc.issue !== issue.issue || doc.mode !== issue.mode)
      throw new Error(`Wrong watchlist: ${issue.id}`)
    stageOriginal(pulseDir, data, issue, doc)
    for (const page of doc.pages) page.slug = slugs.get(page.article) ?? null
    const bytes = JSON.stringify(doc)
    issue.sha256 = createHash('sha256').update(bytes).digest('hex')
    writeFileSync(join(data, 'pulse', `${issue.id}.json`), bytes)
  }
  write('pulse/index.json', issues)
}
if (process.env.WIKIPULSE_USE_FIXTURES !== '1') stageTimeline(local, data)
const comparison = issues.length > 0 && stageComparison(local, data)
const league = issues.length > 0 && existsSync(join(pulseDir, 'league.json'))
if (league) {
  const { active, mature, minimum, models, changes } = read(join(pulseDir, 'league.json'))
  const publicModels = Object.fromEntries(
    Object.entries(models).map(([name, { supported, wins, qualified, regressed, groups }]) => [
      name,
      {
        supported,
        wins,
        qualified,
        regressed,
        groups: Object.fromEntries(
          Object.entries(groups).map(([group, { rows, mae, baseMae }]) => [
            group,
            { rows, mae, baseMae },
          ]),
        ),
      },
    ]),
  )
  write('pulse/league.json', {
    active,
    mature,
    minimum,
    models: publicModels,
    changes: changes.map(({ date, from, to, reason }) => ({ date, from, to, reason })),
  })
}
const coverage = join(local, 'operations/coverage.json')
const cap =
  process.env.WIKIPULSE_USE_FIXTURES !== '1' && existsSync(coverage) ? read(coverage).limit : null
const summary = {
  editions,
  candidateLimit: Number.isSafeInteger(cap) && cap > 0 ? cap : undefined,
  count: pages.size,
  latest,
  followups,
  pulse: issues.length > 0,
  comparison,
  league,
}
writeFileSync(
  join(data, 'bootstrap.js'),
  `window.__EDITION__=${JSON.stringify(summary).replaceAll('<', '\\u003c')};\n`,
)
console.log(`Published ${editions.length} daily editions and ${search.length} searchable articles.`)
