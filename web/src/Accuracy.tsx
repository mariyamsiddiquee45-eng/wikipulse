import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { fetchJson } from './data/client'
import { archive, dateName, DAY, fmt, useFile } from './edition'
import { AdvanceScores } from './Pulse'
import { pulseLink, type RecordEntry } from './pulseData'
import './accuracy.css'

const pct = new Intl.NumberFormat('en', { style: 'percent', maximumFractionDigits: 1 })
const goal = 90

type Group = {
  rows: number
  missing: number
  models: Record<string, { mae: number; wape: number | null }>
}
type Trial = { context: number; nhitsSteps: number; panel: Group; forward: Group }

function OfflineComparison() {
  const { data, error, retry } = useFile('pulse/comparison.json', fetchJson<Trial>)
  const [panel, setPanel] = useState<'panel' | 'forward'>('forward')
  if (error)
    return (
      <button className="action" onClick={retry}>
        {error} Retry model comparison
      </button>
    )
  if (!data) return <p role="status">Loading model comparison…</p>
  const group = data[panel]
  return (
    <section className="paper">
      <div className="pair">
        <h2>Historical benchmark</h2>
        <select
          aria-label="Traffic sample"
          value={panel}
          onChange={(e) => setPanel(e.target.value === 'panel' ? 'panel' : 'forward')}
        >
          <option value="forward">2026 · User traffic</option>
          <option value="panel">2016–17 · All agents</option>
        </select>
      </div>
      <p>
        Not advance predictions. Each model saw the same {data.context} days per article.{' '}
        {fmt(group.rows)} observed counts across days +1, +3 and +7; {group.missing} missing. Lower
        error is better.
      </p>
      <div className="scroll" tabIndex={0} role="region" aria-label="Historical model errors">
        <table>
          <thead>
            <tr>
              <th>Model</th>
              <th>Mean error (views)</th>
              <th>Total error / views</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(group.models)
              .sort(([, a], [, b]) => a.mae - b.mae)
              .map(([name, score]) => (
                <tr key={name} className={name === 'WikiPulse' ? 'our-model' : undefined}>
                  <th scope="row">
                    {name}
                    {name === 'WikiPulse' && <small> · counts only</small>}
                  </th>
                  <td>{score.mae.toFixed(1)}</td>
                  <td>{score.wape === null ? '—' : pct.format(score.wape)}</td>
                </tr>
              ))}
          </tbody>
        </table>
      </div>
      <p className="fine">
        Absolute errors. N-HiTS trained for {data.nhitsSteps} steps per cutoff. This shorter
        WikiPulse trial excludes multi-year history and live signals. Pretrained models may have
        seen historical data. These samples do not represent all Wikipedia pages.
      </p>
      {panel === 'panel' && (
        <p className="fine">
          Selected and reformatted from the{' '}
          <a href="https://doi.org/10.5281/zenodo.4656080">Monash Wikipedia dataset</a>, Godahewa et
          al. (2020), <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>. Includes
          automated traffic.
        </p>
      )}
    </section>
  )
}

function Versions({ records }: { records: RecordEntry[] }) {
  const [horizon, setHorizon] = useState(1)
  const versions = new Map<string, { days: number; rows: number; error: number; copy: number }>()
  for (const r of records) {
    const h = r.advance?.horizons.find((item) => item.days === horizon)
    if (!h) continue
    const model = r.model ?? 'Unknown'
    const series = versions.get(model) ?? { days: 0, rows: 0, error: 0, copy: 0 }
    series.days += Number(h.rows > 0)
    series.rows += h.rows
    series.error += h.error
    series.copy += h.copyError
    versions.set(model, series)
  }
  return (
    <section className="paper">
      <div className="pair">
        <h2>Model versions</h2>
        <select
          aria-label="Model comparison horizon"
          value={horizon}
          onChange={(e) => setHorizon(+e.target.value)}
        >
          {[1, 3, 7].map((n) => (
            <option key={n} value={n}>
              Day +{n}
            </option>
          ))}
        </select>
      </div>
      <p>
        Each version competes with copying the last count on the same pages and dates. Different
        versions faced different days, so a lower error alone does not prove improvement.
      </p>
      <div className="scroll" role="region" tabIndex={0} aria-label="Version comparisons">
        <table>
          <thead>
            <tr>
              <th>Version</th>
              <th>Scored issues</th>
              <th>Counts</th>
              <th>Mean error</th>
              <th>vs. copying</th>
            </tr>
          </thead>
          <tbody>
            {Array.from(versions, ([version, v]) => (
              <tr key={version}>
                <th scope="row">
                  <code title={version}>{version.replace('sha256:', '').slice(0, 10)}</code>
                </th>
                <td>{v.days}</td>
                <td>{fmt(v.rows)}</td>
                <td>{v.rows ? fmt(v.error / v.rows) : '—'}</td>
                <td className={v.copy > v.error ? 'better' : v.error > v.copy ? 'worse' : ''}>
                  {!v.rows
                    ? 'Pending'
                    : v.error === v.copy
                      ? 'Tied'
                      : !v.copy
                        ? 'Worse'
                        : `${pct.format(Math.abs(1 - v.error / v.copy))} ${v.error < v.copy ? 'less' : 'more'} error`}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

export function Scorecard({ records }: { records: RecordEntry[] }) {
  const [count, setCount] = useState(goal)
  const all = records
    .filter((r) => r.mode === 'issued')
    .sort((a, b) => b.issue.localeCompare(a.issue))
  if (!all.length) return <p>No verified advance forecasts yet. Historical replays do not count.</p>
  const issued = all.filter((r) => r.advance)
  const excluded = all.filter((r) => !r.advance)
  const rows = count ? issued.slice(0, count) : issued
  const earliest = all[all.length - 1]!.issue
  const latest = all[0]!.issue
  const scored = issued.filter((r) =>
    r.advance!.horizons.some((h) => h.days === 1 && h.rows > 0),
  ).length
  const gaps = 1 + (Date.parse(latest) - Date.parse(earliest)) / DAY - all.length
  const hits = rows.reduce((n, r) => n + (r.hits ?? 0), 0)
  const below = rows.reduce((n, r) => n + r.checked, 0) - hits
  const missed = rows.reduce((n, r) => n + (r.missed ?? 0), 0)
  const abstained = rows.filter((r) => !r.picks).length
  const observed = rows.some((r) => r.pool > (r.unresolved ?? 0))
  return (
    <>
      <section className="collection">
        <div className="pair">
          <strong>
            {issued.length} of {goal} issue days{issued.length >= goal ? ' · goal met' : ''}
          </strong>
          <span>
            {dateName(earliest)} – {dateName(latest)}
          </span>
        </div>
        <progress
          aria-label="Advance collection"
          aria-valuenow={Math.min(issued.length, goal)}
          value={Math.min(issued.length, goal)}
          max={goal}
        />
        <p>
          {gaps} skipped UTC {gaps === 1 ? 'day' : 'days'} between issues. Day +1 results for{' '}
          {scored} {scored === 1 ? 'issue' : 'issues'}.{' '}
          {scored < 60 ? 'Early evidence: fewer than 60 scored days.' : ''}
        </p>
        {excluded.length > 0 && (
          <details>
            <summary>Excluded from advance scores: {excluded.length} late or unverified</summary>
            <ul>
              {excluded.map((r) => (
                <li key={r.id}>
                  <Link to={pulseLink(r.id)}>{dateName(r.issue)}</Link>
                </li>
              ))}
            </ul>
          </details>
        )}
      </section>
      <section className="paper">
        <div className="pair">
          <h2>Breakout calls</h2>
          <select
            aria-label="Advance sample"
            value={count}
            onChange={(e) => setCount(+e.target.value)}
          >
            <option value={30}>Last 30 issues</option>
            <option value={90}>Last 90 issues</option>
            <option value={0}>All issues</option>
          </select>
        </div>
        <div className="readouts">
          <div>
            <strong>{observed ? hits : '—'}</strong>correct picks
          </div>
          <div>
            <strong>{observed ? below : '—'}</strong>picks below threshold
          </div>
          <div>
            <strong>{observed ? missed : '—'}</strong>breakouts not picked
          </div>
          <div>
            <strong>{abstained}</strong>issues with no picks
          </div>
        </div>
        <p>
          Based on {rows.length} dated {rows.length === 1 ? 'issue' : 'issues'}. A breakout needs at
          least 1,000 views and three times the usual weekday count. Only ranked pages with a known
          outcome count. Forecast errors cover all pages with paired counts.
        </p>
        <AdvanceScores records={rows} />
      </section>
      <Versions records={rows} />
      <section className="paper">
        <h2>Check each call</h2>
        <p>
          Open a dated watchlist to inspect its picks and misses. Original files contain no later
          results. Times refer to local generation in UTC, not proof of web publication.
        </p>
        <div className="scroll" tabIndex={0} role="region" aria-label="Original predictions">
          <table>
            <thead>
              <tr>
                <th>Issue · UTC</th>
                <th>Hits / checked</th>
                <th>Pending picks</th>
                <th>Missed</th>
                <th>Frozen copy</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <th scope="row">
                    <Link to={pulseLink(r.id)}>{dateName(r.issue)}</Link>{' '}
                    {r.issuedAt && new Date(r.issuedAt).toISOString().slice(11, 16)}
                  </th>
                  <td>
                    {!r.picks ? 'No picks' : r.checked ? `${r.hits} / ${r.checked}` : 'Pending'}
                  </td>
                  <td>{r.picks - r.checked}</td>
                  <td>{r.pool === (r.unresolved ?? 0) ? '—' : (r.missed ?? '—')}</td>
                  <td>
                    {r.originalSha256 ? (
                      <a
                        href={`/data/pulse/original/${r.id}.json`}
                        title={`SHA-256: ${r.originalSha256}`}
                        download
                      >
                        Original JSON
                      </a>
                    ) : (
                      '—'
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  )
}

type League = {
  active: string
  mature: number
  minimum: number
  models: Record<
    string,
    {
      supported: number
      wins: number
      groups: Record<string, { rows: number; mae: number | null; baseMae: number | null }>
      qualified: boolean
      regressed: boolean
    }
  >
  changes: { date: string; from: string; to: string; reason: string }[]
}

function LiveModels() {
  const { data, error, retry } = useFile('pulse/league.json', fetchJson<League>)
  const [group, setGroup] = useState('all')
  if (error)
    return (
      <button className="action" onClick={retry}>
        {error} Retry live comparisons
      </button>
    )
  if (!data) return <p role="status">Loading live comparisons…</p>
  const models = Object.entries(data.models)
  const groups = new Set(models.flatMap(([, m]) => Object.keys(m.groups)))
  return (
    <section className="paper">
      <div className="pair">
        <h2>Live model trials</h2>
        {!!groups.size && (
          <select
            aria-label="Live comparison group"
            value={group}
            onChange={(e) => setGroup(e.target.value)}
          >
            {Array.from(groups, (name) => (
              <option key={name} value={name}>
                {name === 'all' ? 'All forecasts' : name}
              </option>
            ))}
          </select>
        )}
      </div>
      <p>
        Selected for the next issue: <strong>{data.active}</strong>. {data.mature} recent issues
        have reached day +7 under this recipe. Switching requires at least {data.minimum} days of
        advance evidence, a 5% reduction in mean error and checks across topics and horizons.
      </p>
      {models.length > 0 && (
        <>
          <div className="scroll" role="region" tabIndex={0} aria-label="Live model results">
            <table>
              <thead>
                <tr>
                  <th>Alternative</th>
                  <th>Counts</th>
                  <th>Mean error</th>
                  <th>WikiPulse error</th>
                  <th>Days won</th>
                  <th>Decision</th>
                </tr>
              </thead>
              <tbody>
                {models.map(([name, m]) => {
                  const scores = m.groups[group]
                  return (
                    <tr key={name}>
                      <th scope="row">{name}</th>
                      <td>{fmt(scores?.rows ?? 0)}</td>
                      <td>{scores?.mae == null ? '—' : fmt(scores.mae)}</td>
                      <td>{scores?.baseMae == null ? '—' : fmt(scores.baseMae)}</td>
                      <td>
                        {m.wins} / {data.mature}
                      </td>
                      <td>
                        {m.regressed
                          ? 'Regression'
                          : data.active === name
                            ? 'Selected'
                            : m.qualified
                              ? 'Eligible'
                              : 'Testing'}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          <p className="fine">
            Mean absolute error in views. A missing alternative uses the original WikiPulse
            estimate. Days won compares total daily error across all forecasts. Decisions use all
            groups together, not the selected filter.
          </p>
        </>
      )}
      {data.changes.length > 0 && (
        <details>
          <summary>Selection history</summary>
          <ul>
            {data.changes.map((c, i) => (
              <li key={i}>
                {dateName(c.date)} · {c.from} → {c.to} ({c.reason})
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  )
}

export default function Accuracy() {
  const { data, error, retry } = useFile(
    archive?.pulse ? 'pulse/index.json' : '',
    fetchJson<RecordEntry[]>,
  )
  useEffect(() => {
    document.title = 'Forecast accuracy · d(wikipedia)/dt'
  }, [])
  return (
    <div className="pulse accuracy">
      <div className="mast">
        <h1>
          Forecast <i>accuracy</i>
        </h1>
        <Link to="/pulse">Back to watchlist →</Link>
      </div>
      {!archive?.pulse ? (
        <p>No advance record yet.</p>
      ) : error ? (
        <button className="action" onClick={retry}>
          {error} Retry
        </button>
      ) : data ? (
        <Scorecard records={data} />
      ) : (
        <p role="status">Reading issued forecasts…</p>
      )}
      {archive?.league && <LiveModels />}
      {archive?.comparison && <OfflineComparison />}
    </div>
  )
}
