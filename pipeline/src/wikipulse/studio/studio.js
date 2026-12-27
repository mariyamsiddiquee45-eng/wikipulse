const el = id => document.getElementById(id)
const number = new Intl.NumberFormat('en-US', { maximumFractionDigits: 1 })
const compact = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 })
const date = new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', day: 'numeric', month: 'short', year: 'numeric' })
const short = new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', day: 'numeric', month: 'short' })
const actions = { e: 'event', r: 'recurring', n: 'noise', s: 'skip', z: 'undo' }
const feedback = { event: 'Event saved', recurring: 'Recurring saved', noise: 'Noise saved', skip: 'Skipped · not labeled', undo: 'Last choice undone' }
let state
let busy = false

function drawChart(item) {
  const svg = el('chart')
  svg.replaceChildren()
  function draw(tag, attrs, text) {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag)
    for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value)
    if (text) node.textContent = text
    svg.append(node)
    return node
  }
  const points = Array.from({ length: 36 }, (_, index) => {
    const day = new Date(Date.parse(item.day) + (index - 28) * 86400000)
    const views = index === 28 ? item.views : item.history[day.toISOString().slice(0, 10)]
    return { day, views, index }
  })
  const peak = Math.max(1, item.baseline ?? 0, ...points.map(p => p.views ?? 0))
  const x = index => 62 + index * 14
  const y = value => 122 - 104 * value / peak
  for (const value of [0, peak / 2, peak]) {
    draw('line', { x1: 62, x2: 552, y1: y(value), y2: y(value), stroke: '#e1e6f1' })
    draw('text', { x: 54, y: y(value) + 4, 'text-anchor': 'end' }, compact.format(value))
  }
  draw('rect', { x: x(28) - 7, width: 14, y: 7, height: 116, fill: '#e1e7ff' })
  if (item.baseline !== null) {
    draw('line', { x1: 62, x2: 552, y1: y(item.baseline), y2: y(item.baseline), stroke: '#a96316', 'stroke-dasharray': '5 4', 'stroke-width': 2 })
  }
  let path = ''
  for (const { index, views } of points) {
    if (views === undefined) continue
    path += `${points[index - 1]?.views === undefined ? 'M' : 'L'}${x(index)} ${y(views)} `
  }
  draw('path', { d: path, stroke: '#3656d7', fill: 'none', 'stroke-width': 2.4, 'stroke-linejoin': 'round' })
  for (const { day, views, index } of points) {
    if ([0, 14, 28, 35].includes(index)) {
      draw('text', { x: x(index), y: 148, 'text-anchor': index === 35 ? 'end' : 'middle', class: index === 28 ? 'selected' : '' }, short.format(day))
    }
    if (views === undefined) continue
    draw('circle', { cx: x(index), cy: y(views), r: index === 28 ? 5.5 : 2, fill: '#3656d7', stroke: index === 28 ? 'white' : 'none', 'stroke-width': 2 })
    const zone = draw('rect', { x: x(index) - 7, y: 0, width: 14, height: 130, fill: 'transparent' })
    const title = document.createElementNS(svg.namespaceURI, 'title')
    title.textContent = `${date.format(day)} · ${number.format(views)} views`
    zone.append(title)
  }
  const missing = points.filter(p => p.views === undefined).length
  el('caption').textContent = `Highlighted: ${date.format(points[28].day)} UTC. ` + (missing ? `Gaps are missing data (${missing} of 36 days), not zero views.` : '28 days before and 7 days after the spike.')
}

function showSummary(expanded) {
  const item = state.item
  const text = item.summary || (item.description ? '' : 'No saved summary. Check Wikipedia or dated news before deciding.')
  const long = text.length > 270
  el('context').hidden = !text
  el('summary').textContent = long && !expanded ? text.slice(0, 270).replace(/\s+\S*$/, '') + '…' : text
  el('more').hidden = !long
  el('more').textContent = expanded ? 'Show less' : 'Read more'
  el('more').setAttribute('aria-expanded', String(expanded))
}

function render(action) {
  const { item, counts, remaining, saved, skipped, undo } = state
  const total = Object.values(counts).reduce((sum, count) => sum + count, 0)
  el('progress').max = Math.max(1, total + remaining + skipped)
  el('progress').value = total
  el('total').textContent = number.format(total)
  el('left').textContent = `${number.format(remaining)} in queue`
  el('session').textContent = `This session: ${saved} saved · ${skipped} skipped`
  el('counts').textContent = `${counts.event || 0} event · ${counts.recurring || 0} recurring · ${counts.noise || 0} noise`
  el('loading').hidden = true
  el('work').hidden = !item
  el('done').hidden = Boolean(item)
  el('undo').disabled = !undo
  el('undo-last').hidden = !undo
  el('revisit').hidden = skipped === 0
  if (!item) {
    el('done-title').textContent = skipped ? 'End of this pass' : 'No more cards to review'
    el('done-text').textContent = skipped ? `${skipped} set aside. Leave them unlabeled or take another look.` : 'All available decisions are saved. You can close this tab.'
    el('source').href = 'https://en.wikipedia.org/'
    return
  }
  el('date').textContent = date.format(new Date(item.day)) + ' UTC'
  el('date').dateTime = item.day
  el('article').textContent = item.article
  el('redirect').hidden = !item.title || item.article === item.title
  el('redirect').textContent = `Wikipedia summary for: ${item.title}`
  el('description').textContent = item.description || ''
  showSummary(false)
  for (const link of ['wiki', 'source', 'news']) el(link).href = item[link]
  el('views').textContent = number.format(item.views)
  el('baseline').textContent = item.baseline === null ? '—' : number.format(item.baseline)
  el('ratio').textContent = item.baseline > 0 ? number.format(item.views / item.baseline) + '×' : '—'
  el('note').value = state.note
  drawChart(item)
  el('status').textContent = feedback[action] || 'Autosave on'
}

async function request(action) {
  if (busy || (action && !state)) return
  if (action === 'undo' && !state.undo) return
  if (action && !state.item && !['undo', 'revisit'].includes(action)) return
  busy = true
  const note = el('note').value
  el('status').textContent = 'Working…'
  el('message').hidden = true
  try {
    const response = await fetch('/api/review', action ? {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ revision: state.revision, action, note }),
    } : {})
    if (!response.ok) throw new Error(await response.text())
    state = await response.json()
    render(action)
    if (action && window.innerWidth <= 860) window.scrollTo(0, 0)
  } catch (error) {
    el('status').textContent = 'Check connection'
    el('error').textContent = error.message || 'Unable to reach the local site.'
    el('message').hidden = false
    el('message').scrollIntoView({ block: 'nearest' })
  } finally {
    busy = false
  }
}

for (const button of document.querySelectorAll('[data-action]')) {
  button.addEventListener('click', event => {
    if (event.detail < 2) request(button.dataset.action)
  })
}
el('more').onclick = () => showSummary(el('more').getAttribute('aria-expanded') !== 'true')
el('help').onclick = () => el('guide').showModal()
el('close').onclick = () => el('guide').close()
document.addEventListener('keydown', event => {
  if (event.ctrlKey || event.altKey || event.metaKey || event.isComposing || el('guide').open) return
  if (event.target === el('note')) {
    if (event.key === 'Escape') el('note').blur()
    return
  }
  const key = event.key.toLowerCase()
  if (event.repeat && (key === 'enter' || key === ' ')) event.preventDefault()
  if (!Object.hasOwn(actions, key) && !['?', 'w', 'f'].includes(key)) return
  event.preventDefault()
  if (event.repeat || busy) return
  if (key === '?') el('guide').showModal()
  else if (actions[key]) request(actions[key])
  else if (state?.item) el(key === 'w' ? 'wiki' : 'news').click()
})
request()
