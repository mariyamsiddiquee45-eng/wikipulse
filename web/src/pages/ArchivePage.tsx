import { Link } from 'react-router-dom'
import { ErrorState, LoadingBlock } from '../components/States'
import { useManifest } from '../data/hooks'
import { dayPath, formatDate } from '../lib/format'
import { usePageMeta } from '../lib/usePageMeta'

function monthLabel(day: string): string {
  return new Date(`${day}T00:00:00Z`).toLocaleDateString('en-US', {
    timeZone: 'UTC',
    month: 'long',
    year: 'numeric',
  })
}

export function ArchivePage() {
  usePageMeta({
    title: 'Archive - WikiPulse',
    description: 'Every published day of Wikipedia pageview spikes, grouped by month.',
  })
  const manifest = useManifest()
  if (manifest.status === 'loading') return <LoadingBlock lines={8} />
  if (manifest.status === 'error') {
    return <ErrorState message={manifest.error} retry={manifest.retry} />
  }

  const days = [...manifest.data.days].reverse()
  const groups = new Map<string, string[]>()
  for (const day of days) {
    const key = day.slice(0, 7)
    const current = groups.get(key) ?? []
    current.push(day)
    groups.set(key, current)
  }

  return (
    <article className="prose stack">
      <header>
        <h1>Archive</h1>
        <p className="muted">
          {days.length} published {days.length === 1 ? 'day' : 'days'}, newest first.
        </p>
      </header>
      {days.length ? (
        [...groups].map(([key, monthDays]) => (
          <section key={key}>
            <h2>{monthLabel(monthDays[0])}</h2>
            <ul className="archive-list">
              {monthDays.map((day) => (
                <li key={day}>
                  <Link to={dayPath(day)}>
                    <time dateTime={day}>{formatDate(day)}</time>
                  </Link>
                </li>
              ))}
            </ul>
          </section>
        ))
      ) : (
        <p>No days are published yet.</p>
      )}
    </article>
  )
}
