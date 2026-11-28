import { Link } from 'react-router-dom'
import { DailyTraffic } from '../components/DailyTraffic'
import { DateScrubber } from '../components/DateScrubber'
import { RankedList } from '../components/RankedList'
import { EmptyState, ErrorState, LoadingBlock } from '../components/States'
import { useDay, useManifest } from '../data/hooks'
import type { Day, Manifest } from '../data/types'
import { dayPath, formatDate } from '../lib/format'
import { usePageMeta } from '../lib/usePageMeta'

function LatestDay({ manifest }: { manifest: Manifest }) {
  const day = useDay(manifest.last_day ?? '')
  if (!manifest.last_day) {
    return (
      <EmptyState title="No complete day is available">
        <p>The export does not contain a complete day yet.</p>
      </EmptyState>
    )
  }
  if (day.status === 'loading') return <LoadingBlock lines={8} />
  if (day.status === 'error' && day.notFound) {
    return (
      <EmptyState title="No events for the latest day">
        <p>The manifest points at {formatDate(manifest.last_day)} but its day file is missing.</p>
        <Link className="button" to={dayPath(manifest.last_day)}>
          Open the day page
        </Link>
      </EmptyState>
    )
  }
  if (day.status === 'error') return <ErrorState message={day.error} retry={day.retry} />
  return <DayContent day={day.data} manifest={manifest} />
}

function DayContent({ day, manifest }: { day: Day; manifest: Manifest }) {
  return (
    <div className="stack">
      <header className="daily-heading">
        <div>
          <p className="daily-source">English Wikipedia · Daily pageviews · UTC</p>
          <h1>Wikipedia pageview spikes</h1>
          <p className="muted">
            Articles people looked up more than usual, grouped by spikes that occurred together.
          </p>
        </div>
        <div className="archive-panel">
          <DateScrubber days={manifest.days} current={day.day} />
        </div>
      </header>
      <section className="card" aria-labelledby="events-heading">
        <h2 id="events-heading">Events on {formatDate(day.day)}</h2>
        <p className="muted small">
          Excess views are the observed count above the expected count across an event’s articles.{' '}
          <Link to="/methods">How the baseline is calculated</Link>
        </p>
        {day.events.length ? (
          <RankedList events={day.events} />
        ) : (
          <EmptyState title="No spike events on this day">
            <p>
              No tracked spike crossed the threshold. Observed traffic is shown below when
              available.
            </p>
          </EmptyState>
        )}
      </section>
      <DailyTraffic day={day} />
    </div>
  )
}

export function HomePage() {
  usePageMeta({
    title: 'WikiPulse - what people looked up on Wikipedia today',
    description:
      'Daily pageview jumps in English Wikipedia, grouped into events. Updated once a day.',
  })
  const manifest = useManifest()
  if (manifest.status === 'loading') return <LoadingBlock lines={8} />
  if (manifest.status === 'error') {
    return <ErrorState message={manifest.error} retry={manifest.retry} />
  }
  return <LatestDay manifest={manifest.data} />
}
