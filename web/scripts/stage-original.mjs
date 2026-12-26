import { createHash } from 'node:crypto'
import { lstatSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { isDeepStrictEqual } from 'node:util'

const DIGEST = /^[0-9a-f]{64}$/
const ISSUED = /^issued-(\d{4}-\d{2}-\d{2})$/

function checkIssuedId(id) {
  if (typeof id !== 'string') throw new Error('Invalid issued watchlist id')
  const match = ISSUED.exec(id)
  if (!match) throw new Error(`Invalid issued watchlist id: ${id}`)
  const day = new Date(`${match[1]}T00:00:00Z`)
  if (Number.isNaN(day.getTime()) || day.toISOString().slice(0, 10) !== match[1])
    throw new Error(`Invalid issued watchlist id: ${id}`)
}

/** Only results may differ between the issued file and its scored projection. */
export function stageOriginal(pulseDir, data, issue, doc) {
  if (issue.mode === 'replay' && issue.originalSha256 === undefined) return
  if (typeof issue.originalSha256 !== 'string' || !DIGEST.test(issue.originalSha256))
    throw new Error(`Invalid original digest: ${issue.id}`)
  checkIssuedId(issue.id)
  if (issue.mode !== 'issued' || doc?.mode !== 'issued' || doc?.id !== issue.id)
    throw new Error(`Original must belong to an issued watchlist: ${issue.id}`)
  const path = join(pulseDir, 'original', `${issue.id}.json`)
  const stat = lstatSync(path, { throwIfNoEntry: false })
  if (!stat || !stat.isFile()) throw new Error(`Expected a regular original file: ${path}`)
  const raw = readFileSync(path)
  if (createHash('sha256').update(raw).digest('hex') !== issue.originalSha256)
    throw new Error(`Damaged original watchlist: ${issue.id}`)
  const original = JSON.parse(raw)
  if (
    !Array.isArray(original?.pages) ||
    !Array.isArray(doc.pages) ||
    original.pages.length !== doc.pages.length
  )
    throw new Error(`Original rows do not match watchlist: ${issue.id}`)
  for (let i = 0; i < original.pages.length; i++) {
    const before = original.pages[i]?.forecast
    const after = doc.pages[i]?.forecast
    if (before == null) continue
    if (
      !Array.isArray(before.outlook) ||
      !Array.isArray(after?.outlook) ||
      before.outlook.length !== after.outlook.length
    )
      throw new Error(`Original forecast rows do not match watchlist: ${issue.id}`)
    for (let j = 0; j < before.outlook.length; j++) {
      const point = before.outlook[j]
      if (
        !point ||
        typeof point !== 'object' ||
        !Object.hasOwn(point, 'actual') ||
        point.actual !== null
      )
        throw new Error(`Original forecast is already scored: ${issue.id}`)
      const scored = after.outlook[j]
      if (!scored || typeof scored !== 'object' || !Object.hasOwn(scored, 'actual'))
        throw new Error(`Missing scored forecast row: ${issue.id}`)
      point.actual = scored.actual
    }
  }
  if (!isDeepStrictEqual(original, doc))
    throw new Error(`Original does not match scored watchlist: ${issue.id}`)
  const target = join(data, 'pulse', 'original', `${issue.id}.json`)
  mkdirSync(dirname(target), { recursive: true })
  writeFileSync(target, raw)
}
