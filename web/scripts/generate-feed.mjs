import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'

const dataDir = resolve(import.meta.dirname, '../public/data')
const manifestPath = resolve(dataDir, 'manifest.json')
const output = resolve(import.meta.dirname, '../public/feed.xml')
const origin = (process.env.WIKIPULSE_SITE_URL || 'http://127.0.0.1:4173').replace(/\/$/, '')

if (!existsSync(manifestPath)) {
  console.warn('No manifest found; skipping the feed.')
  process.exit(0)
}

const manifest = JSON.parse(readFileSync(manifestPath, 'utf8'))
const days = [...manifest.days].sort().reverse().slice(0, 30)
const items = []

for (const day of days) {
  const path = join(dataDir, 'days', `${day}.json`)
  if (!existsSync(path)) continue
  const document = JSON.parse(readFileSync(path, 'utf8'))
  for (const event of document.events) {
    const link = `${origin}/e/${event.id}`
    const members = event.members
      .slice(0, 5)
      .map((member) => member.title)
      .join(', ')
    items.push({
      title: `${event.label} - ${day}`,
      link,
      description: `${event.members.length} article${event.members.length === 1 ? '' : 's'} rose: ${members}.`,
      date: new Date(`${day}T12:00:00Z`),
    })
  }
}

items.sort((a, b) => b.date - a.date)

const escape = (value) =>
  String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&apos;')

const lines = [
  '<?xml version="1.0" encoding="UTF-8"?>',
  '<rss version="2.0">',
  '  <channel>',
  '    <title>d(wikipedia)/dt</title>',
  `    <link>${escape(origin)}</link>`,
  '    <description>Daily pageview spikes on English Wikipedia, grouped into events.</description>',
  '    <language>en</language>',
]
if (manifest.data_through) {
  lines.push(
    `    <lastBuildDate>${new Date(`${manifest.data_through}T12:00:00Z`).toUTCString()}</lastBuildDate>`,
  )
}
for (const item of items.slice(0, 50)) {
  lines.push(
    '    <item>',
    `      <title>${escape(item.title)}</title>`,
    `      <link>${escape(item.link)}</link>`,
    `      <guid isPermaLink="true">${escape(item.link)}</guid>`,
    `      <pubDate>${item.date.toUTCString()}</pubDate>`,
    `      <description>${escape(item.description)}</description>`,
    '    </item>',
  )
}
lines.push('  </channel>', '</rss>', '')

writeFileSync(output, lines.join('\n'), 'utf8')
console.log(`Wrote ${Math.min(items.length, 50)} feed items.`)
