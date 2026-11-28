import { Link } from 'react-router-dom'
import { ErrorState, LoadingBlock } from '../components/States'
import { useManifest, useStatus } from '../data/hooks'
import { formatDate, formatNumber } from '../lib/format'
import { usePageMeta } from '../lib/usePageMeta'

export function StatusPage() {
  usePageMeta({
    title: 'Status - WikiPulse',
    description: 'Publication status, data coverage, and warnings for the WikiPulse archive.',
  })
  const status = useStatus()
  const manifest = useManifest()
  if (status.status === 'loading') return <LoadingBlock lines={6} />
  if (status.status === 'error') {
    return <ErrorState message={status.error} retry={status.retry} />
  }
  const data = status.data

  return (
    <article className="prose stack">
      <header>
        <h1>Status</h1>
        <p className="muted">
          The last publication attempt and the coverage of the published archive.
        </p>
      </header>

      <section>
        <h2>Publication</h2>
        <p>
          <strong>{data.ok ? 'Last run succeeded' : 'Last run failed'}</strong>
          {data.data_through
            ? ` · Data through ${formatDate(data.data_through)} UTC`
            : ' · No complete pageview day is published'}
        </p>
        <p className="muted">
          Last run:{' '}
          {data.last_run
            ? `${formatDate(data.last_run.slice(0, 10))} UTC`
            : 'no completed run recorded'}
        </p>
      </section>

      <section>
        <h2>Archive</h2>
        {manifest.status === 'ready' ? (
          <>
            <p>
              {formatNumber(manifest.data.counts.days)}{' '}
              {manifest.data.counts.days === 1 ? 'day' : 'days'} ·{' '}
              {formatNumber(manifest.data.counts.events)}{' '}
              {manifest.data.counts.events === 1 ? 'event' : 'events'} ·{' '}
              {formatNumber(manifest.data.counts.articles)}{' '}
              {manifest.data.counts.articles === 1 ? 'article' : 'articles'}
            </p>
            <p className="muted">
              {manifest.data.first_day && manifest.data.last_day
                ? `${formatDate(manifest.data.first_day)} to ${formatDate(manifest.data.last_day)} UTC`
                : 'No days are published'}
            </p>
          </>
        ) : (
          <p className="muted">Archive counts are unavailable.</p>
        )}
      </section>

      <section>
        <h2>Warnings</h2>
        {data.warnings.length ? (
          <ul>
            {data.warnings.map((warning) => (
              <li key={warning}>{warning}</li>
            ))}
          </ul>
        ) : (
          <p>No warnings are recorded for the last run.</p>
        )}
      </section>

      <p className="small muted">
        <Link to="/methods">How the measurements work</Link>
      </p>
    </article>
  )
}
