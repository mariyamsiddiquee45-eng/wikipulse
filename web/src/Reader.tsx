import { useEffect, useMemo, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import {
  archive,
  dateName,
  DAY,
  fmt,
  gain,
  multiple,
  offset,
  pathFor,
  short,
  slugOK,
  useEdition,
  useFollowup,
  useHistories,
  type Page,
} from './edition'
import type { Article } from './data/types'

const colors = ['var(--blue)', 'var(--red)', 'var(--gain)']
const inArchive = (day: string) => archive?.editions.some((d) => d.day === day)
const link = (slugs: string[], day: string) =>
  slugs.length === 1 ? `/a/${slugs[0]}?day=${day}` : `/compare?pages=${slugs.join(',')}&day=${day}`
function Labels({ page }: { page: Page }) {
  const c = page.context
  const timing = page.calendar?.period ?? c?.pattern
  return (
    <div className="facets">
      <span>{page.topic}</span>
      <span>{page.shape}</span>
      {timing && timing !== 'Pattern not established' && <span>{timing}</span>}
      {c && <span>{c.trigger}</span>}
    </div>
  )
}
function Context({ page }: { page: Page }) {
  const c = page.context
  return (
    <div className="context">
      <Labels page={page} />
      {c && (
        <>
          <h3>In the news around this date</h3>
          <p>{c.reason}</p>
          <a href={c.url} target="_blank" rel="noreferrer">
            {new URL(c.url).hostname.replace(/^www\./, '')} ↗
          </a>
          <p className="fine">Suggested context, not a confirmed cause of the rise.</p>
        </>
      )}
      {!c && (
        <p>No specific news link established. A jump alone doesn’t tell us why people looked.</p>
      )}
      {page.calendar && (
        <p>
          <a href={page.calendar.url} target="_blank" rel="noreferrer">
            Check the schedule ↗
          </a>
        </p>
      )}
      {page.entity && /^Q\d+$/.test(page.entity) && (
        <a href={`https://www.wikidata.org/wiki/${page.entity}`} target="_blank" rel="noreferrer">
          Explore on Wikidata ↗
        </a>
      )}
    </div>
  )
}

function After({ slug }: { slug: string }) {
  const { data, error, retry } = useFollowup(slug)
  if (error)
    return (
      <button className="action" onClick={retry}>
        Try loading the follow-up again
      </button>
    )
  if (!data) return <p>Opening follow-up…</p>
  const top = Math.max(...data.map((d) => Math.max(d.upper, d.actual)), 1)
  const scale = (n: number) => (n / top) * 1000
  return (
    <section className="paper">
      <span className="kicker">
        After the archive · {dateName(data[0].day)} – {dateName(data.at(-1)!.day)}
      </span>
      <h2>Did the attention last?</h2>
      <p>
        The dot is the actual count. The pale bar is the range expected before each day, using only
        earlier traffic. About four in five days should land inside it. Big surprises can fall far
        outside.
      </p>
      <div className="after">
        <div>
          <b>Day</b>
          <b>Usual range</b>
          <b>Actual</b>
        </div>
        {data.map((r) => (
          <div key={r.day}>
            <span>{dateName(r.day).slice(0, -5)}</span>
            <svg
              viewBox="0 0 1000 26"
              preserveAspectRatio="none"
              role="img"
              aria-label={`Expected ${fmt(r.lower)} to ${fmt(r.upper)}, estimate ${fmt(r.expected)}`}
            >
              <title>
                {fmt(r.lower)} – {fmt(r.upper)} · estimate {fmt(r.expected)}
              </title>
              <rect
                x={scale(r.lower)}
                y="3"
                width={scale(r.upper - r.lower)}
                height="20"
                fill="var(--tick)"
              />
              <path
                stroke="var(--ink)"
                strokeWidth="2"
                vectorEffect="non-scaling-stroke"
                d={`M${scale(r.expected)} 0v26`}
              />
              <path
                d={`M${scale(r.actual)} 13h.1`}
                strokeLinecap="round"
                strokeWidth="11"
                vectorEffect="non-scaling-stroke"
                stroke={r.actual > r.upper || r.actual < r.lower ? 'var(--red)' : 'var(--blue)'}
              />
            </svg>
            <b>{fmt(r.actual)}</b>
          </div>
        ))}
      </div>
      <details>
        <summary>Expected and recorded counts</summary>
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>Date</th>
                <th>Lower</th>
                <th>Estimate</th>
                <th>Upper</th>
                <th>Actual</th>
              </tr>
            </thead>
            <tbody>
              {data.map((r) => (
                <tr key={r.day}>
                  <th>{r.day}</th>
                  <td>{fmt(r.lower)}</td>
                  <td>{fmt(r.expected)}</td>
                  <td>{fmt(r.upper)}</td>
                  <td>{fmt(r.actual)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  )
}

function Story({
  id,
  focus,
  compare,
}: {
  id: string
  focus: string
  compare: (items: string[]) => void
}) {
  const day = `${id.slice(0, 4)}-${id.slice(4, 6)}-${id.slice(6, 8)}`
  const { data, error, retry } = useEdition(inArchive(day) ? day : '')
  const group = data?.articles.filter((a) => a.id === id) ?? []
  const p = group.find((a) => a.slug === focus) ?? group[0]
  useEffect(() => {
    if (p) document.title = `${p.title} · ${dateName(day)} · d(wikipedia)/dt`
  }, [p, day])
  if (!inArchive(day) || (data && !p)) return <Missing />
  if (error)
    return (
      <button className="action" onClick={retry}>
        {error} Retry
      </button>
    )
  if (!p) return <p role="status">Opening story…</p>
  const related = group.filter((a) => a !== p)
  const top = Math.max(...p.series.map((v) => v ?? 0), 1)
  const comparisons = [p, ...related]
    .filter((a) => a.linked)
    .map((a) => a.slug)
    .slice(0, 3)
  return (
    <section className="reader">
      <Link className="back" to={`/d/${day}`}>
        ← {dateName(day)} edition
      </Link>
      <div className="story">
        <div>
          <div className="kicker">
            {p.topic} / {dateName(day)} UTC
          </div>
          <h1>{p.title}</h1>
          <p>{p.description}</p>
          <div className="facts">
            <div>
              <strong>{fmt(p.views)}</strong>views
            </div>
            <div>
              <strong>{p.usual === null ? '—' : `+${fmt(gain(p))}`}</strong>above usual
            </div>
            <div>
              <strong>{multiple(p)}</strong>usual traffic
            </div>
          </div>
          <div className="tools">
            {p.linked && (
              <Link className="action solid" to={link([p.slug], day)}>
                Open full history ↗
              </Link>
            )}
            {comparisons.length > 1 ? (
              <Link className="action" to={link(comparisons, day)}>
                Compare {comparisons.length} pages
              </Link>
            ) : (
              p.linked && (
                <button className="action" onClick={() => compare([p.slug])}>
                  Compare with…
                </button>
              )
            )}
            {!p.linked && (
              <a
                href={`https://en.wikipedia.org/wiki/${encodeURIComponent(p.title.replaceAll(' ', '_'))}`}
              >
                Read on Wikipedia ↗
              </a>
            )}
          </div>
        </div>
        <Context page={p} />
      </div>
      <section className="paper">
        <div className="pair">
          <h2>How it built up</h2>
          <span className="kicker">28 days · views</span>
        </div>
        <div className="bars">
          {p.series.map((n, i) => {
            const height = n === null ? 0 : (n * 100) / top
            const d = offset(day, i - 27)
            const label = `${dateName(d)} · ${n === null ? 'no count' : fmt(n)}`
            return (
              <svg
                role="img"
                aria-label={label}
                key={d}
                viewBox="0 0 10 100"
                preserveAspectRatio="none"
              >
                <title>{label}</title>
                <rect width="10" y={100 - height} height={height} rx="1" />
              </svg>
            )
          })}
        </div>
        <div className="caption">
          <span>{dateName(offset(day, -27))}</span>
          <span>{dateName(day)}</span>
        </div>
        <p className="fine">
          Usual: {p.usual === null ? 'unavailable' : `${fmt(p.usual)} views`}. Measured against
          recent traffic for this weekday. The last bar shows {dateName(day)}.
        </p>
      </section>
      {related.length > 0 && (
        <section className="paper">
          <h2>Rising together</h2>
          <p>These related pages also jumped that day. A shared cause isn’t certain.</p>
          {related.map((q) => (
            <div key={q.slug}>
              <Link className="related pair" to={`/e/${q.id}?focus=${q.slug}`}>
                <strong>{q.title} ↗</strong>
                <span>{fmt(q.views)} views</span>
              </Link>
              {q.context && <Context page={q} />}
            </div>
          ))}
        </section>
      )}
      {archive?.followups.includes(p.slug) && <After slug={p.slug} />}
    </section>
  )
}

function Plot({
  articles,
  day,
  compare,
}: {
  articles: Article[]
  day: string
  compare: (items: string[]) => void
}) {
  const first = articles.map((a) => a.first_day).sort()[0]
  const last = articles
    .map((a) => a.last_day)
    .sort()
    .at(-1)!
  const anchor =
    day >= first && day <= last && /^\d{4}-\d\d-\d\d$/.test(day) && Number.isFinite(Date.parse(day))
      ? day
      : last
  const [range, setRange] = useState(28)
  const [relative, setRelative] = useState(false)
  const [cursor, setCursor] = useState(anchor)
  const initial = range ? offset(anchor, 1 - range) : first
  const start = initial < first ? first : initial
  const end = range ? anchor : last
  const length = Math.round((Date.parse(end) - Date.parse(start)) / DAY) + 1
  const dates = useMemo(() => Array.from({ length }, (_, i) => offset(start, i)), [length, start])
  const active = dates.indexOf(cursor)
  const which = active < 0 ? dates.length - 1 : active
  const indexDay = dates[which]
  const series = useMemo(
    () =>
      articles.map((a) => {
        const lookup = new Map(a.history.map((v) => [v.d, v.v]))
        const values = dates.map((d) => lookup.get(d) ?? null)
        const peak = Math.max(...values.map((n) => n ?? 0))
        return {
          a,
          values,
          peak,
          line: relative
            ? values.map((n) => (n === null ? null : peak ? (100 * n) / peak : 0))
            : values,
        }
      }),
    [articles, dates, relative],
  )
  const highest = relative ? 100 : Math.max(1, ...series.map((s) => s.peak))
  const paths = useMemo(
    () => series.map((s) => pathFor(s.line, 800, 235, highest)),
    [series, highest],
  )
  const [showCounts, setShowCounts] = useState(false)
  const single = articles.length === 1 ? articles[0] : null
  const forecast = single?.forecast?.find((q) => q.day === indexDay)
  const selected = series.map((r) => r.values[which])
  const slugs = articles.map((a) => a.slug)
  useEffect(() => {
    document.title = `${single?.title ?? 'Compare pages'} · d(wikipedia)/dt`
  }, [single])
  return (
    <section className="reader">
      <Link className="back" to={inArchive(anchor) ? `/d/${anchor}` : '/'}>
        ← {inArchive(anchor) ? `${dateName(anchor)} edition` : 'Latest edition'}
      </Link>
      <div className="pair intro">
        <div>
          <span className="kicker">
            {single ? 'Article history' : 'Side by side'} / Daily views
          </span>
          <h1>{single?.title ?? 'Compare attention'}</h1>
          {single?.description && <p>{single.description}</p>}
        </div>
        {articles.length < 3 && (
          <button className="action solid" onClick={() => compare(slugs)}>
            + {single ? 'Compare with…' : 'Add a third page'}
          </button>
        )}
      </div>
      <section className="paper plot">
        <div className="pair">
          <div className="tools" aria-label="Period">
            {[7, 28, 90, 365, 0].map((n) => (
              <button key={n} aria-pressed={range === n} onClick={() => setRange(n)}>
                {n ? `${n}D` : 'All'}
              </button>
            ))}
          </div>
          {!single && (
            <label>
              <input type="checkbox" checked={relative} onChange={() => setRelative(!relative)} />{' '}
              Scale each peak to 100%
            </label>
          )}
          <strong>{dateName(indexDay)} UTC</strong>
        </div>
        <div className="readouts">
          {series.map(({ a, values }, i) => (
            <div key={a.slug}>
              <div className="pair">
                <Link to={link([a.slug], indexDay)}>{a.title}</Link>
                {!single && (
                  <Link
                    aria-label={`Remove ${a.title}`}
                    to={link(
                      slugs.filter((s) => s !== a.slug),
                      anchor,
                    )}
                  >
                    ×
                  </Link>
                )}
              </div>
              <strong>{selected[i] === null ? 'No count' : fmt(selected[i])}</strong>
              <small>
                {values.filter((n) => n !== null).length} of {length} days recorded
              </small>
            </div>
          ))}
        </div>
        <div className="graph">
          <div className="axis">
            {[1, 0.75, 0.5, 0.25, 0].map((n) => (
              <span key={n}>
                {short(n * highest)}
                {relative ? '%' : ''}
              </span>
            ))}
          </div>
          <svg
            role="img"
            aria-label={`Daily traffic from ${dateName(start)} to ${dateName(end)}`}
            viewBox="0 0 800 235"
            preserveAspectRatio="none"
            onPointerMove={(e) => {
              const box = e.currentTarget.getBoundingClientRect()
              const i = Math.max(
                0,
                Math.min(
                  length - 1,
                  Math.round(((e.clientX - box.left) / box.width) * (length - 1)),
                ),
              )
              setCursor(dates[i])
            }}
          >
            {[0, 1, 2, 3, 4].map((n) => (
              <path key={n} d={`M0 ${n * 58.75}H800`} stroke="var(--line)" strokeDasharray="4 5" />
            ))}
            {series.map(({ line, a }, i) => (
              <g key={a.slug}>
                <path
                  stroke={colors[i]}
                  strokeWidth="2.8"
                  vectorEffect="non-scaling-stroke"
                  strokeLinejoin="round"
                  d={paths[i]}
                  fill="none"
                />
                {line.map(
                  (n, k) =>
                    n !== null &&
                    ((line[k - 1] == null && line[k + 1] == null) || k === which) && (
                      <circle
                        key={k}
                        cx={(800 * k) / Math.max(1, length - 1)}
                        cy={235 - (235 * n) / highest}
                        r="5"
                        fill={colors[i]}
                      />
                    ),
                )}
              </g>
            ))}
            <path
              d={`M${(800 * which) / Math.max(1, length - 1)} 0v235`}
              stroke="var(--ink)"
              strokeDasharray="4 3"
            />
          </svg>
        </div>
        <input
          aria-label="Inspect date"
          className="inspect"
          type="range"
          min={0}
          max={length - 1}
          value={which}
          aria-valuetext={dateName(indexDay)}
          onChange={(e) => setCursor(dates[+e.target.value])}
        />
        <div className="caption">
          <span>{dateName(start)}</span>
          <span>{dateName(end)}</span>
        </div>
        <p aria-live="polite">
          {forecast
            ? `Expected range: ${fmt(forecast.lower)}–${fmt(forecast.upper)} views. ${forecast.surprise ? 'Above range.' : ''}`
            : relative
              ? 'Each line shows the share of that page’s peak in this window. Counts above are actual views.'
              : 'Drag the slider or use arrow keys to inspect a date. Gaps mean no count was recorded.'}
        </p>
        <details onToggle={(event) => setShowCounts(event.currentTarget.open)}>
          <summary>Daily counts</summary>
          {showCounts && (
            <div className="scroll">
              <table>
                <thead>
                  <tr>
                    <th>Day</th>
                    {articles.map((a) => (
                      <th key={a.slug}>{a.title}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {dates.map((d, k) => (
                    <tr key={d}>
                      <th>{d}</th>
                      {series.map(({ a, values }) => (
                        <td key={a.slug}>{values[k] === null ? '—' : fmt(values[k])}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </details>
      </section>
      {single && archive?.followups.includes(single.slug) && <After slug={single.slug} />}
      {single && (
        <section className="paper">
          <h2>Days that stood out</h2>
          {single.spikes.toReversed().map((s) => (
            <Link className="related pair" to={`/d/${s.day}?article=${single.slug}`} key={s.day}>
              <b>{dateName(s.day)} ↗</b>
              <span>+{fmt(s.score)} views above usual</span>
            </Link>
          ))}
          {single.extract && <p>{single.extract}</p>}
          <a href={single.url} target="_blank" rel="noreferrer">
            {single.title} on Wikipedia ↗
          </a>
          {single.extract && <small> · Extract licensed CC BY-SA 4.0</small>}
        </section>
      )}
    </section>
  )
}
function Missing() {
  return (
    <div className="paper">
      <h1>Page not found</h1>
      <Link to="/">Latest edition</Link>
    </div>
  )
}
function History({
  slugs,
  day,
  compare,
}: {
  slugs: string[]
  day: string
  compare: (items: string[]) => void
}) {
  const { data, error, retry } = useHistories(slugs)
  if (error)
    return (
      <section className="paper">
        <h1>Page unavailable</h1>
        <button className="action" onClick={retry}>
          Try again
        </button>{' '}
        <Link to="/">Back to the archive</Link>
      </section>
    )
  return data ? (
    <Plot articles={data} day={day} compare={compare} />
  ) : (
    <p role="status">Opening page history…</p>
  )
}
export default function Reader({
  compare,
  pages,
}: {
  compare: (items: string[]) => void
  pages: string[]
}) {
  const { slug, id } = useParams()
  const [params] = useSearchParams()
  if (id) return <Story id={id} focus={params.get('focus') ?? ''} compare={compare} />
  const slugs = slug ? [slug] : [...new Set(pages)]
  if (!slugs.length && !params.has('pages')) {
    return (
      <section className="paper">
        <h1>Compare attention</h1>
        <p>
          Open a page, then choose “Compare with…” to put up to three histories on the same
          timeline.
        </p>
        <button className="action solid" onClick={() => compare([])}>
          Choose first page
        </button>
      </section>
    )
  }
  if (!slugs.length || slugs.length > 3 || !slugs.every(slugOK)) return <Missing />
  return <History slugs={slugs} day={params.get('day') ?? ''} compare={compare} />
}
