import { createHash } from 'node:crypto'
import { cpSync, existsSync, readFileSync, rmSync } from 'node:fs'
import { join, resolve } from 'node:path'

const repo = resolve(import.meta.dirname, '../..')
const exportSource = resolve(process.env.WIKIPULSE_DATA_DIR || join(repo, 'data'), 'export')
const fixtureSource = resolve(import.meta.dirname, '../test-fixtures')
const target = resolve(import.meta.dirname, '../public/data')
const requireExport = process.env.WIKIPULSE_REQUIRE_EXPORT === '1'
const useFixtures = process.env.WIKIPULSE_USE_FIXTURES === '1'

if (requireExport && useFixtures) throw new Error('Choose either a real export or test fixtures.')

if (requireExport) {
  const manifest = JSON.parse(readFileSync(join(exportSource, 'manifest.json'), 'utf8'))
  const yesterday = new Date(Date.now() - 86_400_000).toISOString().slice(0, 10)
  const maxStalenessDays = Number(process.env.WIKIPULSE_MAX_STALENESS_DAYS ?? 3)
  if (!Number.isInteger(maxStalenessDays) || maxStalenessDays < 0 || maxStalenessDays > 7) {
    throw new Error('WIKIPULSE_MAX_STALENESS_DAYS must be an integer from 0 to 7.')
  }
  const dataThrough = manifest.data_through
  const ageDays = dataThrough
    ? (Date.parse(`${yesterday}T00:00:00Z`) - Date.parse(`${dataThrough}T00:00:00Z`)) / 86_400_000
    : Number.NaN
  if (
    manifest.schema_version !== 1 ||
    !Number.isFinite(ageDays) ||
    ageDays < 0 ||
    ageDays > maxStalenessDays ||
    manifest.last_day !== dataThrough ||
    !manifest.days.includes(dataThrough)
  ) {
    throw new Error(
      `Production requires a complete WikiPulse export within ${maxStalenessDays} days of ${yesterday} UTC.`,
    )
  }
  const files = new Set()
  for (const record of manifest.files) {
    if (
      !/^(?:status|methods|models|days\/\d{4}-\d{2}-\d{2}|articles\/[a-z0-9-]{1,2}\/[a-z0-9-]+|search\/[a-z0-9-]{1,2})\.json$/.test(
        record.path,
      ) ||
      files.has(record.path)
    ) {
      throw new Error(`Invalid export path ${record.path}`)
    }
    files.add(record.path)
    const data = readFileSync(join(exportSource, record.path))
    const checksum = createHash('sha256').update(data).digest('hex')
    if (data.length !== record.bytes || checksum !== record.sha256) {
      throw new Error(`Export integrity check failed for ${record.path}`)
    }
  }
  const required = [
    'status.json',
    'methods.json',
    ...manifest.days.map((day) => `days/${day}.json`),
  ]
  if (!required.every((path) => files.has(path))) {
    throw new Error('Production export is missing files required by its manifest.')
  }
  const status = JSON.parse(readFileSync(join(exportSource, 'status.json'), 'utf8'))
  if (
    status.ok !== true ||
    status.data_through !== dataThrough ||
    !Number.isFinite(Date.parse(status.last_run))
  ) {
    throw new Error('Production requires a successful pipeline run for the exported data.')
  }
  rmSync(target, { recursive: true, force: true })
  for (const path of ['manifest.json', ...files]) {
    cpSync(join(exportSource, path), join(target, path))
  }
  console.log(`Validated and copied ${files.size} export files for ${dataThrough} UTC.`)
} else {
  const hasExport = existsSync(join(exportSource, 'manifest.json'))
  if (!hasExport && !useFixtures) {
    throw new Error(
      'No data/export found. Run the pipeline or set WIKIPULSE_USE_FIXTURES=1 for fixture data.',
    )
  }
  const source = useFixtures ? fixtureSource : exportSource
  rmSync(target, { recursive: true, force: true })
  cpSync(source, target, {
    recursive: true,
    filter: (path) => path !== join(source, 'timeline'),
  })
  if (useFixtures) {
    console.warn('Using committed test fixtures.')
  } else {
    console.log(`Copied export data to ${target}`)
  }
}
