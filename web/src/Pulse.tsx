import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { fetchJson } from './data/client'
import { archive, dateName, fmt, keyText, useFile } from './edition'
import PulseArticle from './PulseArticle'
import { pulseLink, result, type Benchmark, type Issue, type RecordEntry } from './pulseData'
import './pulse.css'

const percent = new Intl.NumberFormat('en', { style: 'percent', maximumFractionDigits: 2 })
const rate = (n: number | null) => (n === null ? 'Not available' : percent.format(n))
const modes = { issued: 'Issued', replay: 'Replay' }

function Testing({ metrics: m }: { metrics: Benchmark }) {
  return (
    <details className="pulse-details">
      <summary>Historical tests</summary>
      {!m.rosterSince && (
        <p className="pulse-warning">
          Earlier method: some test dates may precede the choice of pages. These results can be
          biased.
        </p>
      )}
      <p>
        Target dates {dateName(m.start)} – {dateName(m.end)}. These are tests on earlier data, not
        results from issued watchlists. {fmt(m.positives)} breakouts in {fmt(m.rows)} page-days.
      </p>
      <div className="readouts">
        <div>
          <strong>{rate(m.precision)}</strong>of{' '}
          {m.selective ? 'the selected pages' : 'the top ten'} broke out
        </div>
        <div>
          <strong>{rate(m.baselinePrecision)}</strong>by picking the fastest growers instead
        </div>
        <div>
          <strong>{rate(m.recall)}</strong>of all breakouts made the{' '}
          {m.selective ? 'shortlist' : 'top ten'}
        </div>
      </div>
      <p>
        Average absolute error in daily views. Lower is better. The last column shows how often the
        actual count fell inside the forecast range. Only days with all three comparisons are shown.
      </p>
      <div className="scroll" tabIndex={0} role="region" aria-label="Forecast comparisons">
        <table>
          <thead>
            <tr>
              <th>Day</th>
              <th>Cases</th>
              <th>Forecast</th>
              <th>Copy last count</th>
              <th>Usual weekday</th>
              <th>In range</th>
            </tr>
          </thead>
          <tbody>
            {m.horizons.map((h) => (
              <tr key={h.days}>
                <th scope="row">+{h.days}</th>
                <td>{fmt(h.rows)}</td>
                <td>{fmt(h.mae)}</td>
                <td>{fmt(h.baselineMae)}</td>
                <td>{fmt(h.seasonalMae)}</td>
                <td>{rate(h.coverage)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p>
        {m.cross ? (
          <>
            On the same {fmt(m.cross.rows)} day +1 cases, average error was {fmt(m.cross.withMae)}{' '}
            views with other languages and {fmt(m.cross.withoutMae)} without.
          </>
        ) : (
          'Not enough data to test whether other languages helped.'
        )}
      </p>
    </details>
  )
}

/** Weight each observation equally. Never combine replays with advance forecasts. */
export function AdvanceScores({ records }: { records: RecordEntry[] }) {
  const scores = [1, 3, 7].map((days) => ({ days, rows: 0, error: 0, copy: 0, covered: 0 }))
  let checked = 0
  let hits = 0
  let fastHits = 0
  let fastChecked = 0
  for (const record of records) {
    if (record.mode !== 'issued' || !record.advance) continue
    checked += record.checked
    hits += record.hits ?? 0
    fastHits += record.advance.fastHits
    fastChecked += record.advance.fastChecked
    for (const h of record.advance.horizons) {
      const total = scores.find((s) => s.days === h.days)!
      total.rows += h.rows
      total.error += h.error
      total.copy += h.copyError
      total.covered += h.covered
    }
  }
  if (!scores.some((s) => s.rows)) return <p>Waiting for the first advance forecast results.</p>
  return (
    <>
      <h3>Advance forecasts only</h3>
      <p>
        {checked
          ? `${hits} of ${checked} checked picks broke out.`
          : 'No scored picks in this sample.'}{' '}
        {fastChecked > 0 &&
          `Picking the same number of fastest growers: ${fastHits} of ${fastChecked}. `}
        Replays and missing counts are excluded.
      </p>
      <p>Average error in views, compared with copying the last count. Lower is better.</p>
      <div className="scroll" tabIndex={0} role="region" aria-label="Advance forecast scores">
        <table>
          <thead>
            <tr>
              <th>Day</th>
              <th>Checked</th>
              <th>Forecast</th>
              <th>Copy last count</th>
              <th>In range</th>
            </tr>
          </thead>
          <tbody>
            {scores.map((s) => (
              <tr key={s.days}>
                <th scope="row">+{s.days}</th>
                <td>{fmt(s.rows)}</td>
                <td>{s.rows ? fmt(s.error / s.rows) : '—'}</td>
                <td>{s.rows ? fmt(s.copy / s.rows) : '—'}</td>
                <td>{s.rows ? rate(s.covered / s.rows) : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

function RecordBook({ records }: { records: RecordEntry[] }) {
  return (
    <details className="pulse-details">
      <summary>Track record by date</summary>
      <AdvanceScores records={records} />
      <p>Hits are picks that broke out. Only picks with a target-day count are checked.</p>
      {(['issued', 'replay'] as const).map((mode) => {
        const rows = records.filter((r) => r.mode === mode)
        if (!rows.length) return null
        return (
          <div key={mode}>
            <h3>{modes[mode]}</h3>
            <div
              className="scroll"
              tabIndex={0}
              role="region"
              aria-label={`${modes[mode]} results`}
            >
              <table>
                <thead>
                  <tr>
                    <th>Issue date</th>
                    <th>Target day</th>
                    <th>Hits</th>
                    <th>Checked / picks</th>
                    <th>Missed</th>
                    <th>No count</th>
                    <th>Ranked</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.id}>
                      <th scope="row">
                        <Link to={pulseLink(r.id)}>{dateName(r.issue)}</Link>
                      </th>
                      <td>{dateName(r.target)}</td>
                      <td>{r.hits ?? '—'}</td>
                      <td>
                        {r.checked} / {r.picks}
                      </td>
                      <td>{r.missed ?? '—'}</td>
                      <td>{r.unresolved ?? '—'}</td>
                      <td>{fmt(r.pool)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )
      })}
    </details>
  )
}

/** Keep rank and outcome independent of which evidence the reader filters by. */
export function Watchlist({ issue, entry }: { issue: Issue; entry: RecordEntry }) {
  const [params] = useSearchParams()
  const article = params.get('article')
  const [filter, setFilter] = useState(entry.picks ? 'Picks' : 'All')
  const [query, setQuery] = useState('')
  const detail = useRef<HTMLDivElement>(null)
  const { pages, counts, missing } = useMemo(() => {
    const counts = new Map([
      ['Picks', 0],
      ['Missed', 0],
      ['All', issue.pages.length],
      ['News', 0],
      ['Related', 0],
      ['Languages', 0],
      ['Edits', 0],
    ])
    let missing = 0
    const sorted = issue.pages.toSorted(
      (a, b) =>
        (a.forecast?.rank ?? Infinity) - (b.forecast?.rank ?? Infinity) ||
        a.title.localeCompare(b.title),
    )
    const pages = sorted.map((p) => {
      const rank = p.forecast?.rank
      const picked = p.forecast?.picked ?? (rank != null && rank <= entry.picks)
      const outcome = result(p)
      const missed = !picked && outcome === 'Breakout'
      const languages = p.editions.some((e) => e.language !== 'en')
      const edits = p.editions.some((e) => e.edits !== null)
      const tags = [
        picked && 'Picks',
        missed && 'Missed',
        !!p.sources.length && 'News',
        !!p.related.length && 'Related',
        languages && 'Languages',
        edits && 'Edits',
      ].filter((tag) => typeof tag === 'string')
      for (const tag of tags) counts.set(tag, counts.get(tag)! + 1)
      if (outcome === 'No count') missing++
      return { p, rank, picked, outcome, tags, search: keyText(p.title) }
    })
    return { pages, counts, missing }
  }, [issue.pages, entry.picks])
  const words = keyText(query)
  const visible = pages.filter(
    (p) => (filter === 'All' || p.tags.includes(filter)) && p.search.includes(words),
  )
  const selected = article ? pages.find((row) => row.p.article === article)?.p : pages[0]?.p
  useEffect(() => {
    if (!article || !detail.current) return
    const box = detail.current
    if (window.matchMedia('(max-width: 760px)').matches || box.getBoundingClientRect().top < 0) {
      box.focus({ preventScroll: true })
      box.scrollIntoView({ block: 'start' })
    }
  }, [article])
  return (
    <>
      <div className="scoreline">
        <strong>
          {!entry.picks
            ? 'No breakout picks'
            : entry.hits === null
              ? 'No score yet'
              : `${entry.hits} ${entry.hits === 1 ? 'hit' : 'hits'}`}
        </strong>
        <span>
          {entry.picks
            ? `${entry.checked} of ${entry.picks} picks checked`
            : 'No page cleared the evidence threshold. Count forecasts are still available.'}
        </span>
        <button
          onClick={() => {
            setFilter('Missed')
            setQuery('')
          }}
        >
          {counts.get('Missed')} missed {counts.get('Missed') === 1 ? 'breakout' : 'breakouts'} ↓
        </button>
        <span>
          {missing} of {entry.pool} ranked pages without a result
        </span>
      </div>
      <div className="pulse-grid">
        <section id="watchlist" aria-label="Watchlist pages" tabIndex={-1}>
          <div className="pair">
            <h2>Pages to watch</h2>
            <b>{fmt(pages.length)} tracked</b>
          </div>
          <p className="fine">
            A new breakout needs at least 1,000 views and 3× the median of the previous four
            matching weekdays. Pages already spiking aren’t ranked.
            {pages.some(({ p }) => p.forecast?.picked !== undefined) &&
              ' A rank is not a pick. We select up to ten only when earlier results support it.'}
          </p>
          <div className="pulse-filter">
            <select
              aria-label="Show pages"
              value={filter}
              onChange={(e) => {
                setFilter(e.target.value)
                setQuery('')
              }}
            >
              {Array.from(counts, ([group, count]) => (
                <option key={group} value={group}>
                  {group} ({count})
                </option>
              ))}
            </select>
            <input
              type="search"
              placeholder="Find any page…"
              aria-label="Find any tracked page"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value)
                setFilter('All')
              }}
            />
          </div>
          {!visible.length ? (
            <p role="status">
              {filter === 'Picks' && !entry.picks
                ? 'No picks for this issue. Choose All to inspect forecasts.'
                : filter === 'Missed' && !query
                  ? 'No missed breakouts among checked pages.'
                  : 'No pages match. Choose All to see the full group.'}
            </p>
          ) : (
            <ol key={filter + query}>
              {visible.map(({ p, rank, picked, outcome, tags }) => (
                <li key={p.article}>
                  <Link
                    to={pulseLink(issue.id, p.article)}
                    aria-current={selected === p ? 'true' : undefined}
                  >
                    <span className="rank">{rank ?? '—'}</span>
                    <span className="entryTitle">
                      <b>{p.title}</b>
                      <small>{tags.filter((tag) => tag !== 'Picks').join(' · ')}</small>
                    </span>
                    <span className={outcome === 'Breakout' ? 'increase' : ''}>
                      {picked && outcome === 'Breakout' ? 'Hit' : (outcome ?? 'Unranked')}
                    </span>
                  </Link>
                </li>
              ))}
            </ol>
          )}
        </section>
        <div ref={detail} tabIndex={-1}>
          {selected ? (
            <PulseArticle issue={issue} page={selected} key={selected.article} />
          ) : (
            <p role="status">
              This page isn’t in this issue.{' '}
              <Link to={pulseLink(issue.id)}>Show the first page</Link>
            </p>
          )}
        </div>
      </div>
    </>
  )
}

function EditionBody({ entry }: { entry: RecordEntry }) {
  const { data, error, retry } = useFile(`pulse/${entry.id}.json`, fetchJson<Issue>)
  if (error)
    return (
      <button className="action" onClick={retry}>
        {error} Retry
      </button>
    )
  if (!data) return <p role="status">Opening the watchlist…</p>
  return (
    <>
      <div className="issue-line">
        {data.issuedAt && (
          <span>
            Issued {new Date(data.issuedAt).toISOString().slice(0, 19).replace('T', ' ')} UTC
            {Date.parse(data.issuedAt) >= Date.parse(data.target) &&
              ' · Too late for advance credit'}
          </span>
        )}
        {data.metrics ? (
          <Testing metrics={data.metrics} />
        ) : (
          <span>Too early for a historical test on this set of pages.</span>
        )}
      </div>
      {data.pages.length ? (
        <Watchlist issue={data} entry={entry} />
      ) : (
        <p>No pages tracked in this issue.</p>
      )}
    </>
  )
}

/** Select by index id, not a user-provided filename. Never score a replay as an issued list. */
export default function Pulse() {
  const [params, setParams] = useSearchParams()
  const id = params.get('issue')
  const { data, error, retry } = useFile(
    archive?.pulse ? 'pulse/index.json' : '',
    fetchJson<RecordEntry[]>,
  )
  const latest = data?.find((entry) => entry.mode === 'issued')
  const entry = id ? data?.find((e) => e.id === id) : (latest ?? data?.[0])
  const [today] = useState(() => new Date().toISOString().slice(0, 10))
  useEffect(() => {
    const date = entry ? `${modes[entry.mode]} · ${dateName(entry.target)} · ` : ''
    document.title = `${date}Watchlist · d(wikipedia)/dt`
  }, [entry])
  return (
    <div className="pulse">
      <div className="mast">
        <h1>
          Watchlist
          {entry && (
            <>
              {' '}
              for <i>{dateName(entry.target)}</i>
            </>
          )}
        </h1>
        {entry && data && (
          <select
            aria-label="Choose watchlist issue"
            value={entry.id}
            onChange={(e) => setParams({ issue: e.target.value })}
          >
            {data.map((r) => (
              <option key={r.id} value={r.id}>
                {modes[r.mode]} · {dateName(r.issue)}
              </option>
            ))}
          </select>
        )}
      </div>
      {!archive?.pulse || data?.length === 0 ? (
        <p>
          No watchlists available yet. <Link to="/">Browse the daily archive</Link>
        </p>
      ) : error ? (
        <button className="action" onClick={retry}>
          {error} Retry
        </button>
      ) : !data ? (
        <p role="status">Opening watchlist dates…</p>
      ) : !entry ? (
        <p>
          That issue is unavailable. <Link to="/pulse">Open the latest watchlist</Link>
        </p>
      ) : (
        <>
          {latest && latest.issue < today && (
            <p className="pulse-warning" role="status">
              No new issue for {dateName(today)} UTC. Last issued {dateName(latest.issue)}.
            </p>
          )}
          <div className="issue-line">
            <span>
              {entry.mode === 'replay' && <b>Replay · Not issued in advance. </b>}
              Counts through {dateName(entry.cutoff)} UTC.
            </span>
            <Link className="history-link" to="/accuracy">
              Forecast accuracy
            </Link>
            <RecordBook records={data} />
          </div>
          <EditionBody entry={entry} key={entry.id} />
        </>
      )}
    </div>
  )
}
