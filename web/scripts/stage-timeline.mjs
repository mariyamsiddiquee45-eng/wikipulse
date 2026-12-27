import { lstatSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { timelineDay, timelineIndex } from '../src/timelineData.ts'

function read(path) {
  if (!lstatSync(path).isFile()) throw new Error(`Expected a regular timeline file: ${path}`)
  return JSON.parse(readFileSync(path, 'utf8'))
}

/** Only publish indexed rankings. Collector state and unlisted files stay private. */
export function stageTimeline(local, data) {
  const timeline = join(local, 'timeline')
  const source = join(timeline, 'public')
  for (const path of [timeline, source]) {
    const stat = lstatSync(path, { throwIfNoEntry: false })
    if (!stat) return
    if (!stat.isDirectory()) throw new Error(`Expected a timeline directory: ${path}`)
  }
  const path = join(source, 'index.json')
  if (!lstatSync(path, { throwIfNoEntry: false })) return
  const index = timelineIndex(read(path))
  const target = join(data, 'timeline')
  mkdirSync(target)
  for (const day of index.days) {
    const name = `${day}.json`
    const rankings = timelineDay(read(join(source, name)), day)
    writeFileSync(join(target, name), JSON.stringify(rankings))
  }
  writeFileSync(join(target, 'index.json'), JSON.stringify(index))
}
