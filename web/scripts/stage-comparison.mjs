import { lstatSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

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

const isRecord = (value) => value !== null && typeof value === 'object' && !Array.isArray(value)
const isNonnegativeNumber = (value) =>
  typeof value === 'number' && Number.isFinite(value) && value >= 0
const isPositiveInteger = (value) => Number.isSafeInteger(value) && value > 0
const isNonnegativeInteger = (value) => Number.isSafeInteger(value) && value >= 0

function projectModels(groupName, models) {
  if (!isRecord(models)) throw new Error(`Invalid challengers ${groupName} models`)
  if (
    Object.keys(models).length !== MODELS.length ||
    !MODELS.every((name) => Object.hasOwn(models, name))
  )
    throw new Error(`Invalid challengers ${groupName} models`)
  const projected = {}
  for (const name of MODELS) {
    const model = models[name]
    if (!isRecord(model)) throw new Error(`Invalid challenger model: ${name}`)
    const { mae, wape } = model
    if (!isNonnegativeNumber(mae) || !(wape === null || isNonnegativeNumber(wape)))
      throw new Error(`Invalid challenger scores: ${name}`)
    projected[name] = { mae, wape }
  }
  return projected
}

function projectGroup(groupName, group) {
  if (!isRecord(group)) throw new Error(`Invalid challengers ${groupName} group`)
  if (!isPositiveInteger(group.rows) || !isNonnegativeInteger(group.missing))
    throw new Error(`Invalid challengers ${groupName} counts`)
  return {
    rows: group.rows,
    missing: group.missing,
    models: projectModels(groupName, group.models),
  }
}

/** Publish only the validated public comparison projection. */
export function stageComparison(local, data) {
  const source = join(local, 'reports', 'challengers.json')
  const stat = lstatSync(source, { throwIfNoEntry: false })
  if (!stat) return false
  if (!stat.isFile()) throw new Error(`Expected a regular challengers report: ${source}`)
  let report
  try {
    report = JSON.parse(readFileSync(source, 'utf8'))
  } catch {
    throw new Error(`Invalid challengers report: ${source}`)
  }
  if (!isRecord(report)) throw new Error(`Invalid challengers report: ${source}`)
  if (!isPositiveInteger(report.context) || !isPositiveInteger(report.nhitsSteps))
    throw new Error(`Invalid challengers settings: ${source}`)
  const comparison = {
    context: report.context,
    nhitsSteps: report.nhitsSteps,
    panel: projectGroup('panel', report.panel),
    forward: projectGroup('forward', report.forward),
  }
  const pulse = join(data, 'pulse')
  mkdirSync(pulse, { recursive: true })
  writeFileSync(join(pulse, 'comparison.json'), JSON.stringify(comparison))
  return true
}
