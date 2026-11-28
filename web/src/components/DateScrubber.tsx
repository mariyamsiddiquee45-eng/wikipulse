import { useId } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { dayPath, formatDate } from '../lib/format'

const shortDate = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  timeZone: 'UTC',
})

export function DateScrubber({ days, current }: { days: string[]; current?: string }) {
  const navigate = useNavigate()
  const id = useId()
  if (days.length === 0) return null
  const index = current ? days.indexOf(current) : days.length - 1
  const safeIndex = index >= 0 ? index : days.length - 1
  const start = Math.max(0, Math.min(safeIndex - 3, days.length - 7))
  const nearbyDays = days.slice(start, start + 7)

  return (
    <nav className="archive-dates" aria-label="Daily archive">
      <div className="archive-controls">
        <label htmlFor={id}>Archive · {days.length} days</label>
        <select id={id} value={days[safeIndex]} onChange={(e) => navigate(dayPath(e.target.value))}>
          {[...days].reverse().map((day) => (
            <option value={day} key={day}>
              {formatDate(day)}
            </option>
          ))}
        </select>
      </div>
      <div className="archive-links">
        {safeIndex > 0 ? (
          <Link to={dayPath(days[safeIndex - 1])} aria-label="Previous day">
            ‹
          </Link>
        ) : null}
        {nearbyDays.map((day) => (
          <Link
            to={dayPath(day)}
            key={day}
            aria-current={day === current ? 'date' : undefined}
            aria-label={formatDate(day)}
          >
            <time dateTime={day}>{shortDate.format(new Date(day))}</time>
          </Link>
        ))}
        {safeIndex + 1 < days.length ? (
          <Link to={dayPath(days[safeIndex + 1])} aria-label="Next day">
            ›
          </Link>
        ) : null}
      </div>
    </nav>
  )
}
