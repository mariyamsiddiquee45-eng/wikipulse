import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import {
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { stageOriginal } from './stage-original.mjs'

const id = 'issued-2026-01-02'

function fixture(t) {
  const root = mkdtempSync(join(tmpdir(), 'wikipulse-original-'))
  t.after(() => rmSync(root, { recursive: true, force: true }))
  const pulse = join(root, 'pulse/public')
  const data = join(root, 'data')
  mkdirSync(join(pulse, 'original'), { recursive: true })
  const original = Buffer.from(
    JSON.stringify({
      id,
      mode: 'issued',
      issue: '2026-01-02',
      pages: [
        {
          article: 'A',
          forecast: {
            rank: 1,
            outlook: [
              { days: 1, expected: 100, lower: 80, upper: 120, actual: null },
              { days: 3, expected: 130, lower: 100, upper: 160, actual: null },
            ],
          },
        },
        { article: 'B', forecast: null },
      ],
    }),
  )
  const scored = JSON.parse(original)
  scored.pages[0].forecast.outlook[0].actual = 110
  scored.pages[0].forecast.outlook[1].actual = null
  const sourcePath = join(pulse, 'original', `${id}.json`)
  writeFileSync(sourcePath, original)
  const issue = { id, mode: 'issued', issue: '2026-01-02' }
  return {
    root,
    pulse,
    data,
    issue,
    original,
    scored,
    sourcePath,
    target: join(data, 'pulse', 'original', `${id}.json`),
    digest: (bytes) => createHash('sha256').update(bytes).digest('hex'),
  }
}

test('stages untouched original bytes for a matching scored issue', (t) => {
  const { pulse, data, issue, original, scored, target, digest } = fixture(t)
  stageOriginal(pulse, data, { id: 'replay-2025-12-31', mode: 'replay' }, scored)
  assert.equal(existsSync(join(data, 'pulse', 'original', 'replay-2025-12-31.json')), false)
  assert.throws(() => stageOriginal(pulse, data, issue, scored), /Invalid original digest/)
  const before = structuredClone(scored)
  stageOriginal(pulse, data, { ...issue, originalSha256: digest(original) }, scored)
  assert.deepEqual(scored, before)
  assert.deepEqual(readFileSync(target), original)
})

test('rejects tampered hashes, altered forecasts and wrong issues without writing', (t) => {
  const fixtureState = fixture(t)
  const { pulse, data, issue, original, scored, sourcePath, target, digest } = fixtureState
  const writeOriginal = (bytes) => writeFileSync(sourcePath, bytes)
  const json = (doc) => Buffer.from(JSON.stringify(doc))
  const goodHash = digest(original)
  const altered = structuredClone(JSON.parse(original))
  altered.pages[0].forecast.outlook[0].expected = 101
  const extra = structuredClone(JSON.parse(original))
  extra.pages[0].title = 'Changed'
  const rowless = structuredClone(JSON.parse(original))
  rowless.pages[0].forecast.outlook.pop()
  const wrongOriginalId = structuredClone(JSON.parse(original))
  wrongOriginalId.id = 'issued-2026-01-03'
  const cases = [
    [original, { ...issue, originalSha256: '0'.repeat(64) }],
    [json(altered), { ...issue, originalSha256: digest(json(altered)) }],
    [json(extra), { ...issue, originalSha256: digest(json(extra)) }],
    [json(rowless), { ...issue, originalSha256: digest(json(rowless)) }],
    [json(scored), { ...issue, originalSha256: digest(json(scored)) }],
    [json(wrongOriginalId), { ...issue, originalSha256: digest(json(wrongOriginalId)) }],
    [original, { ...issue, originalSha256: goodHash.toUpperCase() }],
    [original, { ...issue, mode: 'replay', originalSha256: goodHash }],
  ]
  for (const [bytes, entry] of cases) {
    writeOriginal(bytes)
    assert.throws(() => stageOriginal(pulse, data, entry, scored), /original|watchlist/i)
    assert.equal(existsSync(target), false)
  }
  writeOriginal(original)
  assert.throws(
    () =>
      stageOriginal(
        pulse,
        data,
        { ...issue, originalSha256: goodHash },
        { ...scored, id: 'issued-2026-01-03' },
      ),
    /issued watchlist/i,
  )
  assert.equal(existsSync(target), false)
  const link = join(fixtureState.root, 'private.json')
  writeFileSync(link, original)
  rmSync(sourcePath)
  symlinkSync(link, sourcePath)
  assert.throws(
    () => stageOriginal(pulse, data, { ...issue, originalSha256: goodHash }, scored),
    /regular original file/i,
  )
  assert.equal(existsSync(target), false)
})
