import assert from 'node:assert/strict'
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
import { stageComparison } from './stage-comparison.mjs'

const MODELS = [
  'Chronos-Bolt tiny',
  'TimesFM 2.5 200M',
  'WikiPulse',
  'N-HiTS',
  'Copy last',
  'Weekly naive',
  'Weekday median',
  'Weekly ETS',
]

function setup(t) {
  const root = mkdtempSync(join(tmpdir(), 'wikipulse-comparison-'))
  t.after(() => rmSync(root, { recursive: true, force: true }))
  const local = join(root, 'local')
  const data = join(root, 'data')
  const reports = join(local, 'reports')
  const source = join(reports, 'challengers.json')
  return {
    root,
    local,
    data,
    source,
    target: join(data, 'pulse', 'comparison.json'),
    write: (value) => {
      mkdirSync(reports, { recursive: true })
      writeFileSync(source, typeof value === 'string' ? value : JSON.stringify(value))
    },
  }
}

function scores(base) {
  return Object.fromEntries(
    MODELS.map((name, index) => [
      name,
      {
        mae: base + index / 4,
        wape: index === 6 ? null : (base + index) / 10,
        note: 'private',
      },
    ]),
  )
}

function reportFixture() {
  return {
    context: 192,
    nhitsSteps: 100,
    seed: 1729,
    selection: 'private selection',
    panels: { panel: 'f'.repeat(64), forward: 'a'.repeat(64) },
    weights: { private: 'weights' },
    libraries: { torch: '2.0' },
    code: { 'challengers.py': 'b'.repeat(64) },
    panel: {
      rows: 240,
      missing: 12,
      models: scores(1),
      horizons: { 1: { rows: 80, missing: 0, models: scores(9) } },
      volume: { lower: { private: true } },
      origins: { '2016-02-15': { private: true } },
      rosters: { '2016-02-15': ['Private article', 'Another article'] },
    },
    forward: {
      rows: 48,
      missing: 0,
      models: scores(2),
      horizons: { 1: { rows: 16, missing: 0, models: scores(8) } },
      rosters: { '2026-11-27': ['Private forward article'] },
    },
  }
}

function expectedScores(base) {
  return Object.fromEntries(
    MODELS.map((name, index) => [
      name,
      { mae: base + index / 4, wape: index === 6 ? null : (base + index) / 10 },
    ]),
  )
}

test('returns false without a report and stages only the public comparison', (t) => {
  const { local, data, target, write } = setup(t)
  assert.equal(stageComparison(local, data), false)
  assert.equal(existsSync(join(data, 'pulse')), false)
  assert.equal(existsSync(target), false)
  write(reportFixture())
  assert.equal(stageComparison(local, data), true)
  const bytes = readFileSync(target, 'utf8')
  assert.deepEqual(JSON.parse(bytes), {
    context: 192,
    nhitsSteps: 100,
    panel: { rows: 240, missing: 12, models: expectedScores(1) },
    forward: { rows: 48, missing: 0, models: expectedScores(2) },
  })
  assert.equal(bytes.includes('rosters'), false)
  assert.equal(bytes.includes('private'), false)
})

test('rejects malformed reports, symlinks, missing competitors and invalid numbers', (t) => {
  const { root, local, data, source, target, write } = setup(t)
  const report = reportFixture()
  const cases = ['not json', 'null', '[]']
  const bad = (mutate) => {
    const copy = structuredClone(report)
    mutate(copy)
    cases.push(copy)
  }
  bad((r) => delete r.context)
  bad((r) => (r.context = 0))
  bad((r) => (r.context = 1.5))
  bad((r) => (r.context = '192'))
  bad((r) => (r.nhitsSteps = 0))
  bad((r) => (r.nhitsSteps = 2.5))
  bad((r) => delete r.panel)
  bad((r) => (r.panel = null))
  bad((r) => (r.panel.rows = 0))
  bad((r) => (r.panel.rows = -1))
  bad((r) => (r.panel.rows = 1.5))
  bad((r) => (r.panel.rows = '240'))
  bad((r) => (r.panel.rows = Number.MAX_SAFE_INTEGER + 1))
  bad((r) => (r.panel.missing = -1))
  bad((r) => (r.panel.missing = 1.5))
  bad((r) => (r.panel.missing = '0'))
  bad((r) => (r.forward.missing = Number.MAX_SAFE_INTEGER + 1))
  bad((r) => delete r.panel.models['WikiPulse'])
  bad((r) => (r.panel.models['Extra model'] = { mae: 1, wape: 1 }))
  bad((r) => delete r.forward.models['Weekly ETS'])
  bad((r) => (r.panel.models['Chronos-Bolt tiny'] = null))
  bad((r) => (r.panel.models['Chronos-Bolt tiny'].mae = -1))
  bad((r) => (r.panel.models['Chronos-Bolt tiny'].mae = '1'))
  bad((r) => delete r.panel.models['Chronos-Bolt tiny'].mae)
  bad((r) => (r.forward.models['TimesFM 2.5 200M'].wape = -0.1))
  bad((r) => (r.forward.models['TimesFM 2.5 200M'].wape = '0.5'))
  bad((r) => delete r.forward.models['TimesFM 2.5 200M'].wape)
  cases.push(JSON.stringify(report).replace('"mae":1,', '"mae":1e999,'))
  for (const value of cases) {
    write(value)
    assert.throws(() => stageComparison(local, data), /Invalid challenger/i)
    assert.equal(existsSync(target), false)
  }
  const privateFile = join(root, 'private-challengers.json')
  writeFileSync(privateFile, JSON.stringify(report))
  rmSync(source)
  symlinkSync(privateFile, source)
  assert.throws(() => stageComparison(local, data), /regular challengers/i)
  assert.equal(existsSync(target), false)
})
