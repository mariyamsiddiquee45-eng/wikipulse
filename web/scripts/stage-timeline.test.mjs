import assert from 'node:assert/strict'
import {
  existsSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { stageTimeline } from './stage-timeline.mjs'

const legacy = '2015-06-30'
const modern = '2015-07-01'
const item = { article: 'São_Paulo', rank: 4, views: 35 }
const daily = { day: modern, source: 'api', hours: 24, articles: [item] }

function fixture(t) {
  const root = mkdtempSync(join(tmpdir(), 'wikipulse-timeline-'))
  t.after(() => rmSync(root, { recursive: true, force: true }))
  const source = join(root, 'timeline/public')
  const data = join(root, 'data')
  const target = join(data, 'timeline')
  mkdirSync(source, { recursive: true })
  mkdirSync(data)
  return {
    root,
    source,
    target,
    write: (name, doc) => writeFileSync(join(source, `${name}.json`), JSON.stringify(doc)),
    stage: () => stageTimeline(root, data),
  }
}

test('stages only listed days, not private state, unlisted days or gap files', (t) => {
  const { root, write, target, stage } = fixture(t)
  stage()
  assert.equal(existsSync(target), false)
  const history = [0, ...Array(27).fill(null)]
  writeFileSync(join(root, 'timeline/checkpoint.json'), 'private')
  write('debug', { private: true })
  write('2015-06-28', { private: true })
  write('2015-06-29', { private: true })
  write('index', { days: [legacy, modern], gaps: ['2015-06-29'] })
  write(legacy, { day: legacy, source: 'desktop', hours: 1, articles: [item] })
  const today = {
    ...daily,
    articles: [
      { ...item, history },
      { ...item, article: 'Rio' },
    ],
  }
  write(modern, today)
  stage()
  assert.deepEqual(readdirSync(target).sort(), [`${legacy}.json`, `${modern}.json`, 'index.json'])
  assert.deepEqual(JSON.parse(readFileSync(join(target, `${modern}.json`), 'utf8')), today)
})

test('rejects traversal, non-calendar dates, overlapping or unordered index entries', (t) => {
  const { write, stage, target } = fixture(t)
  for (const bad of [
    { days: ['../private'], gaps: [] },
    { days: [], gaps: ['2025-02-29'] },
    { days: [legacy], gaps: [legacy] },
    { days: [modern, legacy], gaps: [] },
    { days: [], gaps: [legacy, legacy] },
    { days: [], gaps: [], checkpoint: 'secret' },
  ]) {
    write('index', bad)
    assert.throws(stage, /timeline/i)
    assert.equal(existsSync(target), false)
  }
})

test('refuses links to files outside the public projection', (t) => {
  const { write, root, source, stage, target } = fixture(t)
  write('index', { days: [modern], gaps: [] })
  const privateFile = join(root, 'private.json')
  writeFileSync(privateFile, JSON.stringify(daily))
  symlinkSync(privateFile, join(source, `${modern}.json`))
  assert.throws(stage, /regular timeline file/)
  assert.equal(existsSync(join(target, `${modern}.json`)), false)
})

test('blocks mismatched dates, hours, sources, malformed rankings and private fields', (t) => {
  const { write, target, stage } = fixture(t)
  const desktop = { ...daily, day: legacy, source: 'desktop' }
  for (const bad of [
    { ...daily, day: '2015-07-02' },
    { ...daily, hours: 23 },
    { ...daily, source: 'desktop' },
    { ...desktop, hours: 0 },
    { ...desktop, hours: 25 },
    { ...desktop, articles: [{ ...item, history: Array(28).fill(0) }] },
    { ...daily, articles: [item, item] },
    { ...daily, articles: [item, { ...item, rank: 3, article: 'Other' }] },
    { ...daily, articles: [{ ...item, views: -1 }] },
    { ...daily, articles: [{ ...item, history: [null] }] },
    { ...daily, articles: [{ ...item, history: Array(28).fill(1.5) }] },
    { ...daily, articles: [{ ...item, secret: 'private' }] },
    { ...daily, debug: 'private' },
  ]) {
    const day = bad.day === legacy ? legacy : modern
    write('index', { days: [day], gaps: [] })
    write(day, bad)
    assert.throws(stage, /Invalid timeline/)
    assert.equal(existsSync(join(target, `${day}.json`)), false)
    rmSync(target, { recursive: true, force: true })
  }
})
