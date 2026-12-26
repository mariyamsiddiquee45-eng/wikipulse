import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'

const root = resolve(import.meta.dirname, '..')
const dist = join(root, 'dist')
const data = join(root, 'public/data')
const indexPath = join(dist, 'index.html')

if (!existsSync(indexPath)) {
  console.warn('No dist/index.html found; skipping route metadata.')
  process.exit(0)
}

const base = readFileSync(indexPath, 'utf8')
const origin = (process.env.WIKIPULSE_SITE_URL || 'http://127.0.0.1:4173').replace(/\/$/, '')
const manifestPath = join(data, 'manifest.json')
if (!existsSync(manifestPath)) {
  console.warn('No manifest found; skipping route metadata.')
  process.exit(0)
}
const manifest = JSON.parse(readFileSync(manifestPath, 'utf8'))

const escape = (value) =>
  String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&apos;')

const dateLabel = (value) =>
  new Date(`${value}T00:00:00Z`).toLocaleDateString('en-US', {
    timeZone: 'UTC',
    year: 'numeric',
    month: 'long',
    day: 'numeric',
  })

function buildPage(route, title, description) {
  const url = `${origin}${route}`
  return base
    .replace(/<title>[\s\S]*?<\/title>/, `<title>${escape(title)}</title>`)
    .replace(
      /<meta\s+name="description"\s+content="[^"]*"\s*\/>/,
      `<meta name="description" content="${escape(description)}" />`,
    )
    .replace(
      /<meta\s+property="og:title"\s+content="[^"]*"\s*\/>/,
      `<meta property="og:title" content="${escape(title)}" />`,
    )
    .replace(
      /<meta\s+property="og:description"\s+content="[^"]*"\s*\/>/,
      `<meta property="og:description" content="${escape(description)}" />`,
    )
    .replace(
      '</head>',
      `    <link rel="canonical" href="${escape(url)}" />\n` +
        `    <meta property="og:url" content="${escape(url)}" />\n  </head>`,
    )
}

function writePage(route, title, description) {
  const html = buildPage(route, title, description)
  const target = route === '/' ? indexPath : join(dist, route.slice(1), 'index.html')
  mkdirSync(dirname(target), { recursive: true })
  writeFileSync(target, html, 'utf8')
}

let routes = 0
for (const day of manifest.days) {
  const path = join(data, 'days', `${day}.json`)
  if (!existsSync(path)) continue
  const document = JSON.parse(readFileSync(path, 'utf8'))
  writePage(
    `/d/${day}`,
    `${dateLabel(day)} · d(wikipedia)/dt`,
    `${document.events.length} Wikipedia pageview spike events on ${dateLabel(day)} UTC.`,
  )
  routes += 1
  for (const event of document.events) {
    writePage(
      `/e/${event.id}`,
      `${event.label} · d(wikipedia)/dt`,
      `${event.members.length} Wikipedia articles spiked together on ${dateLabel(day)}.`,
    )
    routes += 1
  }
}

const articleRouteLimit = Number(process.env.WIKIPULSE_MAX_ARTICLE_ROUTES ?? 5000)
if (!Number.isInteger(articleRouteLimit) || articleRouteLimit < 0) {
  throw new Error('WIKIPULSE_MAX_ARTICLE_ROUTES must be a non-negative integer.')
}
let articleRoutes = 0
for (const record of manifest.files) {
  if (articleRoutes >= articleRouteLimit) break
  const match = /^articles\/[a-z0-9-]{1,2}\/([a-z0-9-]+)\.json$/.exec(record.path)
  if (!match) continue
  const article = JSON.parse(readFileSync(join(data, record.path), 'utf8'))
  writePage(
    `/a/${article.slug}`,
    `${article.title} · d(wikipedia)/dt`,
    article.description ??
      `${article.title}: Wikipedia pageview history, spikes, and recent traffic.`,
  )
  articleRoutes += 1
  routes += 1
}

writePage(
  '/status',
  'Data status · d(wikipedia)/dt',
  'See collection dates, gaps and archive coverage.',
)
routes += 1
writePage('/compare', 'Compare pages · d(wikipedia)/dt', 'Compare changes in daily readership.')
routes += 1
writePage(
  '/history',
  'Historical rankings · d(wikipedia)/dt',
  'Browse daily English Wikipedia rankings, from desktop traffic to all-access pageviews.',
)
routes += 1
if (existsSync(join(data, 'pulse/index.json'))) {
  writePage(
    '/accuracy',
    'Forecast accuracy · d(wikipedia)/dt',
    'Inspect original predictions, measured errors, breakout misses and historical benchmarks.',
  )
  routes += 1
  writePage(
    '/pulse',
    'Watchlist · d(wikipedia)/dt',
    'Follow emerging Wikipedia stories and compare dated forecasts with recorded views.',
  )
  routes += 1
}

writeFileSync(
  join(dist, '404.html'),
  buildPage('/404', 'Edition not found · d(wikipedia)/dt', 'This page does not exist.'),
  'utf8',
)

console.log(`Wrote metadata for ${routes} routes and a 404 page.`)
