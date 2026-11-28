import { useState } from 'react'
import { Link } from 'react-router-dom'
import type { Event } from '../data/types'
import { eventPath, formatNumber } from '../lib/format'
import { typeClass } from './typeClass'

const rankings = {
  excess: 'Excess views',
  views: 'Observed views',
  baseline: 'Expected views',
  change: 'Percentage increase',
  score: 'Spike score',
}

type Ranking = keyof typeof rankings

function eventTotals(event: Event) {
  const views = event.members.reduce((total, member) => total + member.views, 0)
  const expected = event.members.reduce<number | null>(
    (total, member) =>
      total === null || member.baseline === null ? null : total + member.baseline,
    0,
  )
  return {
    event,
    views,
    baseline: expected,
    excess: expected === null ? null : views - expected,
    change: expected === null || expected === 0 ? null : ((views - expected) / expected) * 100,
    score: event.score,
  }
}

function display(value: number | null, ranking: Ranking): string {
  if (value === null) return 'Unavailable'
  const amount = formatNumber(Math.round(value))
  return ranking === 'change' ? `${amount}%` : amount
}

export function RankedList({ events }: { events: Event[] }) {
  const [ranking, setRanking] = useState<Ranking>('excess')
  const rows = events.map(eventTotals).sort((left, right) => {
    const a = left[ranking] ?? -Infinity
    const b = right[ranking] ?? -Infinity
    return a === b ? left.event.id.localeCompare(right.event.id) : b - a
  })
  const maximum = Math.max(1, ...rows.map((row) => row[ranking] ?? 0))

  return (
    <>
      <label className="ranking-control">
        Rank by
        <select value={ranking} onChange={(event) => setRanking(event.target.value as Ranking)}>
          {Object.entries(rankings).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <div className="ranking-scroll" role="region" aria-label="Event rankings" tabIndex={0}>
        <table className="ranking-table">
          <thead>
            <tr>
              <th scope="col">Event</th>
              {ranking !== 'views' ? <th scope="col">Observed</th> : null}
              {ranking !== 'baseline' ? <th scope="col">Expected</th> : null}
              <th scope="col" aria-sort="descending">
                {rankings[ranking]}
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.event.id} className="event-item">
                <th scope="row">
                  <Link className="event-title" to={eventPath(row.event.id)}>
                    {row.event.label}
                  </Link>
                  <div className="event-meta">
                    <span className={`badge ${typeClass(row.event.type)}`}>{row.event.type}</span>
                    <span>
                      {row.event.members.length}{' '}
                      {row.event.members.length === 1 ? 'article' : 'articles'}
                    </span>
                  </div>
                </th>
                {ranking !== 'views' ? <td>{display(row.views, 'views')}</td> : null}
                {ranking !== 'baseline' ? <td>{display(row.baseline, 'baseline')}</td> : null}
                <td className="ranking-value">
                  <strong>{display(row[ranking], ranking)}</strong>
                  {row[ranking] !== null && row[ranking] > 0 ? (
                    <progress
                      className="score-progress"
                      max={maximum}
                      value={row[ranking]}
                      aria-hidden="true"
                    />
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}
