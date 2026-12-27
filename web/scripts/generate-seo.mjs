import { existsSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'

const sitemapPath = resolve(import.meta.dirname, '../public/sitemap.xml')
const robotsPath = resolve(import.meta.dirname, '../public/robots.txt')
const configuredOrigin = process.env.WIKIPULSE_SITE_URL
if (!configuredOrigin) {
  rmSync(sitemapPath, { force: true })
  rmSync(robotsPath, { force: true })
  console.log('WIKIPULSE_SITE_URL is empty; skipping sitemap and robots.')
  process.exit(0)
}
const url = new URL(configuredOrigin)
const local = url.hostname === 'localhost' || url.hostname === '127.0.0.1'
if ((url.protocol !== 'https:' && !local) || url.href !== `${url.origin}/`) {
  throw new Error('WIKIPULSE_SITE_URL must be a public HTTPS origin or a local HTTP origin.')
}
const siteUrl = url.origin
const exportDir = resolve(import.meta.dirname, '../public/data')
const manifestPath = resolve(exportDir, 'manifest.json')
if (!existsSync(manifestPath)) {
  console.warn('No manifest found; skipping sitemap and robots.')
  process.exit(0)
}
const manifest = JSON.parse(readFileSync(manifestPath, 'utf8'))
const urls = ['/', '/status']
if (existsSync(resolve(exportDir, 'timeline/index.json'))) urls.push('/history')
if (existsSync(resolve(exportDir, 'pulse/index.json'))) urls.push('/pulse', '/accuracy')
for (const day of manifest.days) {
  urls.push(`/d/${day}`)
  const dayPath = resolve(exportDir, 'days', `${day}.json`)
  if (!existsSync(dayPath)) continue
  const document = JSON.parse(readFileSync(dayPath, 'utf8'))
  for (const event of document.events) urls.push(`/e/${event.id}`)
}
for (const { path } of manifest.files) {
  const article = /^articles\/[a-z0-9-]{1,2}\/([a-z0-9-]+)\.json$/.exec(path)
  if (article) urls.push(`/a/${article[1]}`)
}
const sitemap = [
  '<?xml version="1.0" encoding="UTF-8"?>',
  '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
  ...urls.map((path) => `  <url><loc>${siteUrl}${path}</loc></url>`),
  '</urlset>',
  '',
].join('\n')
writeFileSync(sitemapPath, sitemap, 'utf8')
writeFileSync(robotsPath, `User-agent: *\nAllow: /\nSitemap: ${siteUrl}/sitemap.xml\n`, 'utf8')
console.log(`Wrote sitemap with ${urls.length} URLs.`)
