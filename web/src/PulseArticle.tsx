import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { dateName, fmt, offset, pathFor, short } from './edition'
import { duration, pulseLink, result, type Issue, type PulsePage } from './pulseData'

function History({ page, cutoff }: { page: PulsePage; cutoff: string }) {
  const [range, setRange] = useState(page.history.length)
  const [cursor, setCursor] = useState(range - 1)
  const plot = useMemo(() => {
    const values = page.history.slice(-range)
    const counts = values.filter((v) => v !== null)
    const peak = Math.max(...counts, 0)
    return { values, peak, path: pathFor(values, 640, 116, peak), recorded: counts.length }
  }, [page, range])
  if (!range) return <p>No recorded history in this issue.</p>
  const n = plot.values[cursor]
  const date = dateName(offset(cutoff, cursor + 1 - range))
  const label = `${date} · ${n === null ? 'No count' : `${fmt(n)} views`}`
  const x = (i: number) => (640 * i) / Math.max(1, range - 1)
  return (
    <div className="pulse-history">
      <div className="pair">
        <strong>{label}</strong>
        <div className="tools" role="group" aria-label="History length">
          {[28, 90, page.history.length].map((days, i) =>
            i < 2 && days >= page.history.length ? null : (
              <button
                key={days}
                aria-pressed={range === days}
                onClick={() => {
                  setRange(days)
                  setCursor(days - 1)
                }}
              >
                {days}D
              </button>
            ),
          )}
        </div>
      </div>
      <svg
        viewBox="0 0 640 116"
        preserveAspectRatio="none"
        role="img"
        aria-label={
          plot.recorded
            ? `${range} days of English Wikipedia views, peak ${fmt(plot.peak)}`
            : `No recorded views in the last ${range} days`
        }
        onPointerMove={(e) => {
          const box = e.currentTarget.getBoundingClientRect()
          const i = Math.round(((e.clientX - box.left) / box.width) * (range - 1))
          setCursor(Math.max(0, Math.min(range - 1, i)))
        }}
      >
        {[0, 58, 116].map((y) => (
          <path key={y} d={`M0 ${y}H640`} stroke="#ffffff40" strokeDasharray="4 5" />
        ))}
        <path
          d={plot.path}
          fill="none"
          stroke="currentColor"
          strokeLinejoin="round"
          strokeWidth="2"
        />
        <path d={`M${x(cursor)} 0v116`} stroke="white" strokeDasharray="3 3" />
        {plot.values.map((v, i, a) =>
          v !== null && (i === cursor || (a[i - 1] == null && a[i + 1] == null)) ? (
            <circle
              key={i}
              cx={x(i)}
              cy={plot.peak ? 116 - (116 * v) / plot.peak : 116}
              r={i === cursor ? 5 : 2}
              fill={i === cursor ? 'var(--orange)' : 'currentColor'}
            />
          ) : null,
        )}
      </svg>
      <input
        type="range"
        aria-label="Inspect view history"
        min={0}
        max={range - 1}
        value={cursor}
        aria-valuetext={label}
        onChange={(e) => setCursor(+e.target.value)}
      />
      <div className="caption">
        <span>{dateName(offset(cutoff, 1 - range))}</span>
        <span>{plot.recorded} days recorded</span>
        <span>{dateName(cutoff)}</span>
      </div>
    </div>
  )
}

function Outlook({ page, issue }: { page: PulsePage; issue: Issue }) {
  const f = page.forecast
  return (
    <section className="paper outlook">
      <h3>Will it last?</h3>
      {!f ? (
        <p>No forecast available for this page in this issue.</p>
      ) : (
        <>
          <p>{duration(f.outlook)}</p>
          {Object.entries(f.signals ?? {}).map(([kind, day]) => (
            <p className="fine" key={kind}>
              {kind === 'news'
                ? 'Current events mention'
                : kind === 'fixture'
                  ? 'Football fixture'
                  : kind === 'release'
                    ? 'US film release'
                    : 'Scheduled ceremony'}{' '}
              · {dateName(day)}
            </p>
          ))}
          <table aria-label="Forecast and actual daily views">
            <thead>
              <tr>
                <th>Day</th>
                <th>Estimate</th>
                <th>Range</th>
                <th>Actual</th>
              </tr>
            </thead>
            <tbody>
              {f.outlook.map(({ days, expected, lower, upper, actual }) => (
                <tr key={days}>
                  <th scope="row">
                    +{days}
                    <small>{dateName(offset(issue.issue, days))}</small>
                  </th>
                  <td>{fmt(expected)}</td>
                  <td>
                    {fmt(lower)}–<wbr />
                    {fmt(upper)}
                  </td>
                  <td>
                    {actual === null ? (
                      'No count'
                    ) : (
                      <>
                        <b>{fmt(actual)}</b>
                        <small>
                          {actual < lower ? 'Below' : actual > upper ? 'Above' : 'In range'}
                        </small>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p>
            {f.rank === null ? (
              'Not ranked for a new breakout.'
            ) : (
              <>
                <b>{result(page)}</b> · Breakout at {fmt(f.threshold)} views or more on{' '}
                {dateName(issue.target)}.
                {f.picked &&
                  ' The breakout model looks for unusual jumps. The count model estimates typical traffic, so its range can sit below that threshold.'}
              </>
            )}
          </p>
          <small>
            Daily views, not totals. Ranges aim to contain 80% of counts. All estimates use the same
            cutoff; actuals are added later.
          </small>
        </>
      )}
    </section>
  )
}

const languageNames = new Intl.DisplayNames('en', { type: 'language' })
const rise = (day: string | null) => (day ? `First rise ${dateName(day)}` : 'No rise recorded')
const byRise = (a: { firstRise: string | null }, b: { firstRise: string | null }) =>
  (a.firstRise ?? 'z').localeCompare(b.firstRise ?? 'z')

function Editions({ page, cutoff }: { page: PulsePage; cutoff: string }) {
  const editions = page.editions.toSorted(byRise)
  const [cursor, setCursor] = useState(27)
  const day = dateName(offset(cutoff, cursor - 27))
  return (
    <section className="paper movements">
      <h3>Across languages</h3>
      {!editions.some((e) => e.language !== 'en') && (
        <p>No other Wikipedia edition available for comparison.</p>
      )}
      {editions.length > 0 && (
        <>
          <p className="fine">
            Sorted by first recorded rise in 28 days. Each line uses its own scale. Language tells
            us which edition people read, not where they live.
          </p>
          <label>
            Views on {day}
            <input
              type="range"
              min={0}
              max={27}
              value={cursor}
              aria-valuetext={day}
              onChange={(e) => setCursor(+e.target.value)}
            />
          </label>
          {editions.map(({ language, url, title, firstRise, series, edits }) => {
            const counts = series.filter((v) => v !== null)
            const selected = series[cursor]
            return (
              <div className="movement" key={language}>
                <div>
                  <a target="_blank" rel="noreferrer" href={url}>
                    {languageNames.of(language)} · <bdi>{title.replaceAll('_', ' ')}</bdi> ↗
                  </a>
                  <small>{rise(firstRise)}</small>
                </div>
                <svg className="spark" viewBox="-2 -2 112 35" aria-hidden="true">
                  <path
                    d={pathFor(series, 108, 30, Math.max(1, ...counts))}
                    stroke="currentColor"
                    strokeWidth="2"
                    fill="none"
                  />
                  <path d={`M${cursor * 4} 0v30`} stroke="var(--red)" />
                </svg>
                <div>
                  <strong>{selected == null ? 'No count' : fmt(selected)}</strong>
                  <small>{counts.length}/28 days</small>
                </div>
                <small>{edits === null ? 'Edits unknown' : `${fmt(edits)} edits`}</small>
              </div>
            )
          })}
          <p className="fine">
            A rise means at least 50 views and 3× the usual weekday count. Edits are changes to the
            page on {dateName(cutoff)} UTC, not views.
          </p>
        </>
      )}
    </section>
  )
}

/** A page in the original watch cohort, including unranked pages. */
export default function PulseArticle({ page, issue }: { page: PulsePage; issue: Issue }) {
  const english = page.editions.find((e) => e.language === 'en')
  const f = page.forecast
  return (
    <article className="pulse-article" aria-labelledby="pulse-title">
      <div className="headline">
        <div className="kicker">
          English Wikipedia {f?.rank && `· Rank ${f.rank}`}
          {f?.picked !== undefined && (f.picked ? ' · Breakout pick' : ' · Not picked')}
          {f?.growth != null && ` · ${short(f.growth)}× previous day at cutoff`}
        </div>
        <h2 id="pulse-title">{page.title}</h2>
        <div className="tools">
          <a
            href={`https://en.wikipedia.org/wiki/${encodeURIComponent(page.article)}`}
            target="_blank"
            rel="noreferrer"
          >
            Read on Wikipedia ↗
          </a>
          {page.slug && <Link to={`/a/${page.slug}`}>Open archive history →</Link>}
        </div>
        <History page={page} cutoff={issue.cutoff} />
      </div>
      <Outlook page={page} issue={issue} />
      <section className="paper evidence">
        <h3>Why now?</h3>
        <p className="fine">
          {english ? `${rise(english.firstRise)} in English.` : 'English rise date unavailable.'}{' '}
          {page.sources.length
            ? 'Possible explanations, not confirmed causes.'
            : 'Unknown. No matching news found for this issue.'}
        </p>
        {page.sources.map((source) => (
          <div key={source.url}>
            <small>
              {dateName(source.day)} · {source.publisher}
              {source.trigger && ` · ${source.trigger}`}
            </small>
            <a href={source.url} target="_blank" rel="noreferrer">
              {source.title} ↗
            </a>
          </div>
        ))}
        <h3>Related stories</h3>
        {!page.related.length && <p>No related pages established in this group.</p>}
        {page.related.toSorted(byRise).map((story) => (
          <div key={story.article}>
            <Link to={pulseLink(issue.id, story.article)}>
              {story.article.replaceAll('_', ' ')} →
            </Link>
            <small>
              {rise(story.firstRise)} · {story.reason}
            </small>
          </div>
        ))}
      </section>
      <Editions page={page} cutoff={issue.cutoff} />
      <a className="back" href="#watchlist">
        ↑ Back to watchlist
      </a>
    </article>
  )
}
