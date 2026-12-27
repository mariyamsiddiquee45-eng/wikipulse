import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { fetchJson, NotFoundError } from './data/client'
import { DAY, dateName, fmt, offset, pathFor, useFile } from './edition'
import {
  FIRST_ALL_ACCESS,
  FIRST_DAY,
  isDay,
  timelineDay,
  timelineIndex,
  type Rankings,
  type TimelineIndex,
} from './timelineData'
import './history.css'

async function loadIndex(path: string, signal: AbortSignal) {
  try {
    return timelineIndex(await fetchJson(path, signal))
  } catch (error) {
    if (error instanceof NotFoundError) return { days: [], gaps: [] }
    throw error
  }
}

async function loadRankings(day: string, signal: AbortSignal) {
  return timelineDay(await fetchJson(`timeline/${day}.json`, signal), day)
}

function Coverage({ index, end }: { index: TimelineIndex; end: string }) {
  const modern = end >= FIRST_ALL_ACCESS
  const label = modern ? 'All access' : 'Desktop only'
  const start = modern ? FIRST_ALL_ACCESS : FIRST_DAY
  const total = (Date.parse(end) - Date.parse(start)) / DAY + 1
  const inEra = (d: string) => d >= start && d <= end
  const first = index.days.find(inEra)
  const last = index.days.findLast(inEra)
  const gap = index.gaps.findLast(inEra)
  const available = index.days.reduce((n, d) => n + Number(inEra(d)), 0)
  const gaps = index.gaps.reduce((n, d) => n + Number(inEra(d)), 0)
  return (
    <section className="history-era" aria-label={label}>
      <div className="pair">
        <strong>{label}</strong>
        <small>
          {dateName(start)} – {dateName(end)}
        </small>
      </div>
      <progress aria-label={`${label} days available`} value={available} max={total} />
      <p>
        <b>
          {fmt(available)} of {fmt(total)} days
        </b>{' '}
        · {fmt(gaps)} {gaps === 1 ? 'gap' : 'gaps'} · {fmt(total - available - gaps)} not collected
      </p>
      <div className="history-jumps">
        {first && <Link to={`?day=${first}`}>First: {dateName(first)}</Link>}
        {last && last !== first && <Link to={`?day=${last}`}>Latest: {dateName(last)}</Link>}
        {gap && <Link to={`?day=${gap}`}>Latest gap</Link>}
      </div>
    </section>
  )
}

const medianFormat = new Intl.NumberFormat('en-US')

function Prior({ history }: { history: (number | null)[] }) {
  const counts = history.filter((n) => n !== null).sort((a, b) => a - b)
  if (!counts.length) return <small>No prior counts</small>
  const mid = Math.floor(counts.length / 2)
  const median = counts.length % 2 ? counts[mid] : (counts[mid - 1] + counts[mid]) / 2
  const high = Math.max(1, counts.at(-1)!)
  return (
    <div className="history-prior">
      <svg
        className="spark"
        viewBox="-2 -2 112 34"
        role="img"
        aria-label={`Previous 28 days of user views: ${history.map((n) => n ?? 'missing').join(', ')}`}
      >
        <path
          d={pathFor(history, 108, 30, high)}
          stroke="currentColor"
          strokeWidth="2"
          fill="none"
        />
        {history.map((n, i) =>
          n !== null && history[i - 1] == null && history[i + 1] == null ? (
            <circle key={i} cx={4 * i} cy={30 - (30 * n) / high} r="2" fill="currentColor" />
          ) : null,
        )}
      </svg>
      <small>
        Median {medianFormat.format(median)} · {counts.length}/28 days
      </small>
    </div>
  )
}

function RankingTable({ data }: { data: Rankings }) {
  const [limit, setLimit] = useState(50)
  const { articles, hours, source } = data
  return (
    <>
      <p>
        {source === 'desktop'
          ? 'Desktop traffic only. These counts are not comparable with all-access pageviews.'
          : 'All-access pageviews from the Wikimedia Pageviews API.'}{' '}
        {hours < 24 ? (
          <strong className="history-partial">Partial day: {hours} of 24 hours recorded.</strong>
        ) : (
          '24 hours recorded.'
        )}
      </p>
      {articles.some((p) => p.history) && (
        <p className="fine">
          Charts show daily user views for the 28 days before this date. Missing counts leave gaps
          and are excluded from the median.
        </p>
      )}
      {articles.length ? (
        <table aria-label={`English Wikipedia rankings for ${dateName(data.day)}`}>
          <thead>
            <tr className="labels">
              <th scope="col">Rank</th>
              <th scope="col">Article</th>
              <th scope="col">Views</th>
            </tr>
          </thead>
          <tbody>
            {articles.slice(0, limit).map((p) => (
              <tr key={p.article}>
                <td className="rank">{p.rank}</td>
                <td>
                  <div className="history-page">
                    <a href={`https://en.wikipedia.org/wiki/${encodeURIComponent(p.article)}`}>
                      {p.article.replaceAll('_', ' ')}
                    </a>
                    {p.history && <Prior history={p.history} />}
                  </div>
                </td>
                <td>{fmt(p.views)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p>No articles ranked this day.</p>
      )}
      {limit < articles.length && (
        <button className="action more" onClick={() => setLimit(limit + 50)}>
          Show {Math.min(50, articles.length - limit)} more ↓
        </button>
      )}
    </>
  )
}

function Browse({ index, day }: { index: TimelineIndex; day: string }) {
  const [, setParams] = useSearchParams()
  const [end] = useState(() => new Date(Date.now() - DAY).toISOString().slice(0, 10))
  const valid = isDay(day) && day >= FIRST_DAY && day <= end
  const previous = valid ? index.days.findLast((d) => d < day) : undefined
  const next = valid ? index.days.find((d) => d > day) : undefined
  const available = valid && index.days.includes(day)
  const { data, error, retry } = useFile(available ? day : '', loadRankings)
  return (
    <>
      <div className="history-coverage">
        <Coverage index={index} end={offset(FIRST_ALL_ACCESS, -1)} />
        <Coverage index={index} end={end} />
      </div>
      <nav className="history-dates" aria-label="Historical dates">
        <button
          className="action"
          disabled={!previous}
          onClick={() => previous && setParams({ day: previous })}
        >
          ← Previous available{previous && ` · ${dateName(previous)}`}
        </button>
        <input
          aria-label="Choose ranking date"
          type="date"
          min={FIRST_DAY}
          max={end}
          value={valid ? day : ''}
          onChange={(e) => {
            if (e.target.value && e.target.validity.valid) setParams({ day: e.target.value })
          }}
        />
        <button
          className="action"
          disabled={!next}
          onClick={() => next && setParams({ day: next })}
        >
          Next available{next && ` · ${dateName(next)}`} →
        </button>
      </nav>
      <section>
        <div aria-live="polite">
          {valid && (
            <h2>
              {dateName(day)} {data && <sup>{fmt(data.articles.length)} articles</sup>}
            </h2>
          )}
          {!valid ? (
            <p>
              Choose a date from {dateName(FIRST_DAY)} through {dateName(end)}.{' '}
              <Link to="/history">Open the latest rankings</Link>
            </p>
          ) : !available ? (
            <p>
              {index.gaps.includes(day)
                ? 'Gap: collection was attempted, but rankings were unavailable.'
                : 'Rankings have not been collected for this date yet.'}
            </p>
          ) : error ? (
            <button className="action" onClick={retry}>
              {error} Retry
            </button>
          ) : !data ? (
            <p>Opening rankings…</p>
          ) : null}
        </div>
        {data && <RankingTable data={data} key={day} />}
      </section>
    </>
  )
}

/** Open only the requested day, using the newest available ranking by default. */
export default function History() {
  const [params] = useSearchParams()
  const { data, error, retry } = useFile('timeline/index.json', loadIndex)
  const latest = data?.days.at(-1) ?? data?.gaps.at(-1)
  const day = params.get('day') ?? latest
  useEffect(() => {
    document.title = `${isDay(day) ? `${dateName(day)} · ` : ''}Historical rankings · d(wikipedia)/dt`
  }, [day])
  return (
    <div className="history ledger">
      <div className="mast">
        <h1>
          Historical <i>rankings</i>
        </h1>
        <Link className="action" to="/">
          ← Daily edition
        </Link>
      </div>
      <p>
        English Wikipedia · UTC. These are recorded views, not forecasts. Ranks can skip filtered
        pages.
      </p>
      {error ? (
        <button className="action" onClick={retry}>
          {error} Retry
        </button>
      ) : !data ? (
        <p role="status">Opening historical dates…</p>
      ) : !latest || day === undefined ? (
        <p>No historical rankings available yet.</p>
      ) : (
        <Browse index={data} day={day} />
      )}
    </div>
  )
}
