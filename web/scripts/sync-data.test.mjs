import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'

test('production data rejects a missing or corrupted export and accepts verified files', (t) => {
  const root = mkdtempSync(join(tmpdir(), 'wikipulse-export-'))
  t.after(() => rmSync(root, { recursive: true, force: true }))
  const scripts = join(root, 'web/scripts')
  mkdirSync(scripts, { recursive: true })
  const script = join(scripts, 'sync-data.mjs')
  copyFileSync(fileURLToPath(new URL('./sync-data.mjs', import.meta.url)), script)
  const run = (extra = {}) =>
    spawnSync(process.execPath, [script], {
      env: {
        ...process.env,
        WIKIPULSE_REQUIRE_EXPORT: '1',
        WIKIPULSE_USE_FIXTURES: '',
        WIKIPULSE_DATA_DIR: join(root, 'data'),
        ...extra,
      },
      encoding: 'utf8',
    })
  assert.notEqual(run().status, 0)
  const defaultRun = spawnSync(process.execPath, [script], {
    env: {
      ...process.env,
      WIKIPULSE_REQUIRE_EXPORT: '',
      WIKIPULSE_USE_FIXTURES: '',
      WIKIPULSE_DATA_DIR: join(root, 'data'),
    },
    encoding: 'utf8',
  })
  assert.notEqual(defaultRun.status, 0)
  assert.match(defaultRun.stderr, /No data\/export found/)
  const date = new Date(Date.now() - 2 * 86_400_000).toISOString().slice(0, 10)
  const source = join(root, 'data/export')
  mkdirSync(join(source, 'days'), { recursive: true })
  const records = Object.entries({
    'status.json': { ok: true, data_through: date, last_run: new Date().toISOString() },
    'methods.json': {},
    [`days/${date}.json`]: { day: date, events: [] },
  }).map(([path, value]) => {
    const bytes = JSON.stringify(value)
    writeFileSync(join(source, path), bytes)
    return {
      path,
      bytes: Buffer.byteLength(bytes),
      sha256: createHash('sha256').update(bytes).digest('hex'),
    }
  })
  writeFileSync(
    join(source, 'manifest.json'),
    JSON.stringify({
      schema_version: 1,
      data_through: date,
      last_day: date,
      days: [date],
      files: records,
    }),
  )
  writeFileSync(join(source, 'local-only.txt'), 'unlisted')
  const valid = run()
  assert.equal(valid.status, 0, valid.stderr)
  const tooOld = run({ WIKIPULSE_MAX_STALENESS_DAYS: '0' })
  assert.notEqual(tooOld.status, 0)
  assert.match(tooOld.stderr, /within 0 days/)
  const target = join(root, 'web/public/data')
  assert.ok(existsSync(join(target, `days/${date}.json`)))
  assert.ok(!existsSync(join(target, 'local-only.txt')))
  writeFileSync(join(source, 'methods.json'), '{}\n')
  const invalid = run()
  assert.notEqual(invalid.status, 0)
  assert.match(invalid.stderr, /integrity check failed/)
  assert.ok(existsSync(join(target, `days/${date}.json`)))
})
