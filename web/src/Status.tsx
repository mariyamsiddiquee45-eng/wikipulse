import { useEffect } from 'react'
import { Link } from 'react-router-dom'
import { fetchJson, NotFoundError } from './data/client'
import type { Manifest } from './data/types'
import { archive, DAY, dateName, fmt, offset, useFile } from './edition'
import type { RecordEntry } from './pulseData'
import { FIRST_ALL_ACCESS, FIRST_DAY, timelineIndex, type TimelineIndex } from './timelineData'
import './status.css'

type FreshnessKind = 'fresh' | 'stale' | 'future' | 'none'

type FreshnessInfo = {
  kind: FreshnessKind
  relative: string
  banner?: { title: string; text: string }
}

const loadManifest = (path: string, signal: AbortSignal) => fetchJson<Manifest>(path, signal)

async function loadTimeline(path: string, signal: AbortSignal): Promise<TimelineIndex> {
  try {
    return timelineIndex(await fetchJson<unknown>(path, signal))
  } catch (error) {
    if (error instanceof NotFoundError) return { days: [], gaps: [] }
    throw error
  }
}

async function loadPulse(path: string, signal: AbortSignal): Promise<RecordEntry[]> {
  try {
    const records = await fetchJson<RecordEntry[]>(path, signal)
    if (!Array.isArray(records)) throw new Error('Invalid watchlist index')
    return records
  } catch (error) {
    if (error instanceof NotFoundError) return []
    throw error
  }
}

function daysBetween(from: string, to: string) {
  return Math.round((Date.parse(to) - Date.parse(from)) / DAY)
}

function freshness(dataThrough: string | null, today: string): FreshnessInfo {
  if (!dataThrough) return { kind: 'none', relative: '' }
  const yesterday = offset(today, -1)
  if (dataThrough > today) {
    const ahead = daysBetween(today, dataThrough)
    return {
      kind: 'future',
      relative: `Dated ${ahead} ${ahead === 1 ? 'day' : 'days'} in the future`,
      banner: {
        title: 'Future data.',
        text: `The watermark is ${dateName(dataThrough)} UTC, after today (${dateName(today)} UTC). Check the publishing clock.`,
      },
    }
  }
  const age = daysBetween(dataThrough, today)
  const relative =
    age === 0 ? 'Updated today' : age === 1 ? 'Updated yesterday' : `Updated ${age} days ago`
  if (dataThrough < offset(yesterday, -1)) {
    const behind = daysBetween(dataThrough, yesterday)
    return {
      kind: 'stale',
      relative,
      banner: {
        title: 'Stale data.',
        text: `The watermark is ${dateName(dataThrough)} UTC, ${behind} days behind yesterday (${dateName(yesterday)} UTC). New editions may be missing.`,
      },
    }
  }
  return { kind: 'fresh', relative }
}

function LoadError({ message, retry }: { message: string; retry?: () => void }) {
  if (!retry) return <p role="alert">{message}</p>
  return (
    <button className="action" onClick={retry}>
      {message} Retry
    </button>
  )
}

function FreshnessSection({
  manifest,
  today,
  error,
  retry,
}: {
  manifest?: Manifest
  today: string
  error?: string
  retry?: () => void
}) {
  if (!manifest) {
    return (
      <section className="paper status-section" aria-labelledby="freshness-heading">
        <h2 id="freshness-heading">Freshness</h2>
        {error ? (
          <LoadError message={error} retry={retry} />
        ) : (
          <p role="status">Reading publication watermark…</p>
        )}
      </section>
    )
  }
  const yesterday = offset(today, -1)
  const info = freshness(manifest.data_through, today)
  const first = manifest.days[0]
  const last = manifest.days.at(-1)
  const editions =
    !first || !last
      ? 'No daily editions have been published yet.'
      : manifest.days.length === 1
        ? `1 daily edition published for ${dateName(first)}.`
        : `${fmt(manifest.days.length)} daily editions published from ${dateName(first)} to ${dateName(last)}.`
  return (
    <>
      {info.banner && (
        <div className={`status-banner ${info.kind}`} role="status">
          <strong>{info.banner.title}</strong> {info.banner.text}
        </div>
      )}
      <section className="paper status-section" aria-labelledby="freshness-heading">
        <div className="pair status-pair">
          <h2 id="freshness-heading">Freshness</h2>
          {info.kind !== 'none' && (
            <span className={`status-pill ${info.kind}`}>
              {info.kind === 'stale' ? 'Stale' : info.kind === 'future' ? 'Future data' : 'Fresh'}
            </span>
          )}
        </div>
        {manifest.data_through ? (
          <p className="status-freshness">
            <span className="status-date">{dateName(manifest.data_through)}</span>
            <span>{info.relative}</span>
          </p>
        ) : (
          <p>No complete pageview day has been published yet.</p>
        )}
        <p className="fine">
          Data through is the last complete UTC pageview day. Today is {dateName(today)} UTC and
          yesterday is {dateName(yesterday)} UTC.
        </p>
        <p className="fine">{editions}</p>
      </section>
    </>
  )
}

function CoverageCard({
  index,
  label,
  id,
  start,
  end,
}: {
  index: TimelineIndex
  label: string
  id: string
  start: string
  end: string
}) {
  const total = end >= start ? daysBetween(start, end) + 1 : 0
  const inRange = (day: string) => day >= start && day <= end
  const available = new Set(index.days.filter(inRange)).size
  const retryGaps = new Set(index.gaps.filter(inRange)).size
  const notImported = Math.max(0, total - available - retryGaps)
  const shown = Math.min(available, total)
  return (
    <section className="status-era" aria-labelledby={id}>
      <div className="pair status-era-head">
        <h3 id={id}>{label}</h3>
        <small>
          {dateName(start)} – {dateName(end)}
        </small>
      </div>
      {total > 0 ? (
        <>
          <p className="status-count">
            <strong>{fmt(shown)}</strong> of {fmt(total)} eligible days
          </p>
          <progress aria-label={`${label} coverage`} value={shown} max={total} />
        </>
      ) : (
        <p>No eligible calendar days in this range yet.</p>
      )}
      <p className="status-split">
        <span>
          <b>{fmt(retryGaps)}</b> retry {retryGaps === 1 ? 'gap' : 'gaps'}
        </span>
        <span>
          <b>{fmt(notImported)}</b> not yet imported
        </span>
      </p>
    </section>
  )
}

function CoverageSection({
  index,
  yesterday,
  error,
  retry,
}: {
  index?: TimelineIndex
  yesterday: string
  error?: string
  retry?: () => void
}) {
  const desktopEnd = offset(FIRST_ALL_ACCESS, -1)
  return (
    <section className="status-coverage" aria-labelledby="coverage-heading">
      <div className="pair status-pair">
        <h2 id="coverage-heading">Ranking coverage</h2>
        <span className="fine">Through yesterday, {dateName(yesterday)} UTC</span>
      </div>
      <p>
        Available days out of every eligible calendar day. Retry gaps are dates where collection was
        attempted and failed; unlisted dates have not been imported yet. All-access and desktop-only
        counts are reported separately.
      </p>
      {error ? (
        <LoadError message={error} retry={retry} />
      ) : !index ? (
        <p role="status">Reading ranking coverage…</p>
      ) : (
        <div className="status-coverage-grid">
          <CoverageCard
            index={index}
            label="All-access"
            id="coverage-all-access"
            start={FIRST_ALL_ACCESS}
            end={yesterday}
          />
          <CoverageCard
            index={index}
            label="Desktop"
            id="coverage-desktop"
            start={FIRST_DAY}
            end={desktopEnd}
          />
        </div>
      )}
    </section>
  )
}

function issuedOnly(records: RecordEntry[]) {
  return records
    .filter((record) => record.mode === 'issued' && record.advance != null)
    .filter((record) => {
      const stamp = record.issuedAt ? Date.parse(record.issuedAt) : Number.NaN
      return (
        Number.isFinite(stamp) &&
        new Date(stamp).toISOString().slice(0, 10) === record.issue &&
        stamp < Date.parse(record.target)
      )
    })
    .sort((a, b) => b.issue.localeCompare(a.issue) || b.id.localeCompare(a.id))
}

function summarizePulse(records: RecordEntry[]) {
  const issued = issuedOnly(records)
  const latest = issued[0] ?? null
  let missing = 0
  let scored: string | null = null
  for (const record of issued) {
    missing += Math.max(0, record.picks - record.checked)
    for (const horizon of record.advance?.horizons ?? []) {
      const target = offset(record.issue, horizon.days)
      if (horizon.rows > 0 && (!scored || target > scored)) scored = target
    }
  }
  const dates = [...new Set(issued.map((record) => record.issue))].sort()
  let skipped = 0
  if (dates.length > 1) {
    skipped = Math.max(0, daysBetween(dates[0], dates.at(-1)!) + 1 - dates.length)
  }
  return { latest, missing, scored, skipped }
}

function PulseFacts({ records }: { records: RecordEntry[] }) {
  const { latest, missing, scored, skipped } = summarizePulse(records)
  if (!latest) {
    return (
      <p>No issued predictions yet. Replays and late or unverified issues are never counted.</p>
    )
  }
  const stamp =
    latest.issuedAt && Number.isFinite(Date.parse(latest.issuedAt))
      ? new Date(latest.issuedAt).toISOString().slice(11, 16)
      : null
  return (
    <>
      <dl className="status-facts">
        <div>
          <dt>Newest issued prediction</dt>
          <dd>
            <strong>{dateName(latest.issue)}</strong>
            <small>
              {stamp ? `Issued ${stamp} UTC · ` : ''}target {dateName(latest.target)}
            </small>
          </dd>
        </div>
        <div>
          <dt>Newest actual scored date</dt>
          <dd>
            <strong>{scored ? dateName(scored) : 'Waiting for results'}</strong>
            <small>
              {scored ? 'Target day with recorded counts' : 'No target-day counts scored yet'}
            </small>
          </dd>
        </div>
        <div>
          <dt>Missing recommended results</dt>
          <dd>
            <strong>{fmt(missing)}</strong>
            <small>recommended pages without a target-day count</small>
          </dd>
        </div>
        <div>
          <dt>Skipped issue days</dt>
          <dd>
            <strong>{fmt(skipped)}</strong>
            <small>UTC days without an issued list between issued dates</small>
          </dd>
        </div>
      </dl>
      <p className="fine">Replays and late or unverified issues never count in these figures.</p>
    </>
  )
}

function PulseSection({
  records,
  error,
  retry,
}: {
  records?: RecordEntry[] | null
  error?: string
  retry?: () => void
}) {
  return (
    <section className="paper status-section" aria-labelledby="predictions-heading">
      <div className="pair status-pair">
        <h2 id="predictions-heading">Predictions</h2>
        <span className="fine">Issued forecasts only</span>
      </div>
      {error ? (
        <LoadError message={error} retry={retry} />
      ) : records === undefined ? (
        <p role="status">Reading watchlists…</p>
      ) : records === null ? (
        <p>Dated watchlists have not been published yet.</p>
      ) : (
        <PulseFacts records={records} />
      )}
    </section>
  )
}

export function StatusView({
  manifest,
  timeline,
  pulse,
  candidateLimit,
  now = new Date(),
  manifestError,
  timelineError,
  pulseError,
  retryManifest,
  retryTimeline,
  retryPulse,
}: {
  manifest?: Manifest
  timeline?: TimelineIndex
  candidateLimit?: number
  pulse?: RecordEntry[] | null
  now?: Date | string
  manifestError?: string
  timelineError?: string
  pulseError?: string
  retryManifest?: () => void
  retryTimeline?: () => void
  retryPulse?: () => void
}) {
  const today = (typeof now === 'string' ? now : now.toISOString()).slice(0, 10)
  const yesterday = offset(today, -1)
  return (
    <div className="status">
      <div className="mast status-mast">
        <div>
          <h1>Data status</h1>
          <p className="status-lede">
            Publication freshness, archive coverage and forecast results. All dates and times are
            UTC.
          </p>
        </div>
        <nav className="status-links" aria-label="Related pages">
          <Link to="/history">Historical rankings</Link>
          <Link to="/accuracy">Forecast accuracy</Link>
          <Link to="/pulse">Watchlist</Link>
        </nav>
      </div>
      <FreshnessSection
        manifest={manifest}
        today={today}
        error={manifestError}
        retry={retryManifest}
      />
      {candidateLimit !== undefined && (
        <p className="fine">
          Daily editions screen up to {fmt(candidateLimit)} candidate pages per day. That limit does
          not apply to the historical rankings or the forecast watchlist.
        </p>
      )}
      <CoverageSection
        index={timeline}
        yesterday={yesterday}
        error={timelineError}
        retry={retryTimeline}
      />
      <PulseSection records={pulse} error={pulseError} retry={retryPulse} />
    </div>
  )
}

export default function Status() {
  const manifest = useFile('manifest.json', loadManifest)
  const timeline = useFile('timeline/index.json', loadTimeline)
  const pulsePublished = archive?.pulse === true
  const pulse = useFile(pulsePublished ? 'pulse/index.json' : '', loadPulse)
  useEffect(() => {
    document.title = 'Data status · d(wikipedia)/dt'
  }, [])
  return (
    <StatusView
      manifest={manifest.data}
      candidateLimit={archive?.candidateLimit}
      timeline={timeline.data}
      pulse={pulsePublished ? pulse.data : null}
      manifestError={manifest.error}
      timelineError={timeline.error}
      pulseError={pulsePublished ? pulse.error : undefined}
      retryManifest={manifest.retry}
      retryTimeline={timeline.retry}
      retryPulse={pulsePublished ? pulse.retry : undefined}
    />
  )
}
