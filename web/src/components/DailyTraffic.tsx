import { Link } from 'react-router-dom'
import type { Day } from '../data/types'
import { articlePath, formatNumber } from '../lib/format'

export function DailyTraffic({ day }: { day: Day }) {
  const rows = day.traffic
  if (!rows?.length) return null
  return (
    <section className="card traffic-panel" aria-labelledby="traffic-heading">
      <h2 id="traffic-heading">Article traffic</h2>
      <p className="small muted">Top tracked articles by observed Wikimedia pageviews.</p>
      <ol className="traffic-list">
        {rows.map((row) => (
          <li key={row.slug}>
            <Link to={articlePath(row.slug)}>{row.title}</Link>
            <progress value={row.views} max={Math.max(1, rows[0].views)} aria-hidden="true" />
            <strong>{formatNumber(row.views)}</strong>
          </li>
        ))}
      </ol>
    </section>
  )
}
