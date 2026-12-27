import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import {
  BrowserRouter,
  Link,
  Navigate,
  Route,
  Routes,
  useLocation,
  useNavigate,
  useParams,
  useSearchParams,
} from 'react-router-dom'
import {
  archive,
  dateName,
  factor,
  fmt,
  gain,
  matching,
  multiple,
  offset,
  pathFor,
  primeEdition,
  slugOK,
  useEdition,
  useIndex,
  type Page,
} from './edition'
import SpotArt from './SpotArt'

const Accuracy = lazy(() => import('./Accuracy'))
const Status = lazy(() => import('./Status'))
const History = lazy(() => import('./History'))
const Pulse = lazy(() => import('./Pulse'))
const Reader = lazy(() => import('./Reader'))
const days = archive?.editions ?? []
const last = days.at(-1)?.day ?? ''
const maximum = Math.max(1, ...days.map((d) => d.count))
const dayLink = (day: string) => `/d/${day}`
const story = (p: Page) => `/e/${p.id}?focus=${p.slug}`

function Search({ close, comparing }: { close: () => void; comparing: string[] }) {
  const modal = useRef<HTMLDialogElement>(null)
  const [query, setQuery] = useState('')
  const [index, setIndex] = useState(0)
  const navigate = useNavigate()
  const { data, error, retry } = useIndex()
  const results = data ? matching(data, query).filter(([slug]) => !comparing.includes(slug)) : []
  const choose = (s: string) => {
    const date = new URLSearchParams(window.location.search).get('day')
    const anchor = date && days.some((d) => d.day === date) ? `&day=${date}` : ''
    close()
    navigate(
      comparing.length ? `/compare?pages=${[...comparing, s].join(',')}${anchor}` : `/a/${s}`,
    )
  }
  useEffect(() => {
    const el = modal.current!
    el.showModal()
    el.querySelector('input')?.focus()
    return () => el.close()
  }, [])
  return (
    <dialog
      ref={modal}
      aria-labelledby="finder-title"
      onCancel={close}
      onClick={(e) => {
        if (e.target === modal.current) close()
      }}
    >
      <div className="finder">
        <div className="pair">
          <h2 id="finder-title">{comparing.length ? 'Add to comparison' : 'Find a page'}</h2>
          <button className="round" aria-label="Close search" onClick={close}>
            ×
          </button>
        </div>
        <input
          role="combobox"
          aria-label="Search article titles"
          placeholder="Type a name or topic…"
          value={query}
          autoComplete="off"
          onChange={(e) => {
            setQuery(e.target.value)
            setIndex(0)
          }}
          aria-controls="choices"
          aria-expanded={true}
          aria-activedescendant={results.length ? `option${index}` : undefined}
          onKeyDown={(e) => {
            if (!results.length) return
            if (e.key === 'Enter') {
              e.preventDefault()
              choose(results[index][0])
            }
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
              e.preventDefault()
              const next =
                (index + (e.key === 'ArrowDown' ? 1 : -1) + results.length) % results.length
              setIndex(next)
              document.getElementById(`option${next}`)?.scrollIntoView({ block: 'nearest' })
            }
          }}
        />
        {error ? (
          <button onClick={retry}>Reload index</button>
        ) : !data ? (
          <p>Opening index…</p>
        ) : !query ? (
          <p>Search {fmt(data.length)} articles in this archive. Use ↑ ↓ and Enter to open.</p>
        ) : !results.length ? (
          <p>No matching pages in this archive.</p>
        ) : null}
        <div role="listbox" aria-label="Matching pages" id="choices">
          {results.map(([s, name, topic], i) => (
            <button
              type="button"
              role="option"
              aria-selected={index === i}
              onClick={() => choose(s)}
              onPointerMove={() => setIndex(i)}
              key={s}
              id={`option${i}`}
            >
              <b>{name}</b>
              <small>{topic}</small>
            </button>
          ))}
        </div>
      </div>
    </dialog>
  )
}

function ThemeSwitch() {
  const [dark, setDark] = useState(() => document.documentElement.dataset.theme === 'dark')
  const label = dark ? 'Switch to light theme' : 'Switch to dark theme'
  return (
    <button
      className="round theme-switch"
      aria-label={label}
      title={label}
      onClick={() => {
        const theme = dark ? 'light' : 'dark'
        document.documentElement.dataset.theme = theme
        setDark(!dark)
        try {
          localStorage.setItem('wikipulse-theme', theme)
        } catch {
          // Session-only choice when storage is disabled.
        }
      }}
    >
      <svg width="21" height="21" viewBox="0 0 24 24" aria-hidden="true">
        {dark ? (
          <>
            <circle cx="12" cy="12" r="4.5" />
            <path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5" />
          </>
        ) : (
          <path d="M20.9 13.4A9 9 0 0 1 10.6 3.1a9 9 0 1 0 10.3 10.3Z" />
        )}
      </svg>
    </button>
  )
}

function Mast({ surprise }: { surprise: () => void }) {
  return (
    <div className="mast daily-mast">
      <h1>
        What caught <i>our attention?</i>
      </h1>
      <div className="edition-links">
        <span className="kicker">English Wikipedia · UTC</span>
        <Link className="history-link" to="/history">
          Historical rankings ↗
        </Link>
      </div>
      {days.length > 1 && (
        <button
          className="shuffle"
          aria-label="Surprise me with a different edition"
          title="Surprise me with a different edition"
          onClick={surprise}
        >
          <svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true">
            <rect x="3" y="3" width="18" height="18" rx="5" />
            {[7.5, 16.5].map((x) =>
              [7.5, 16.5].map((y) => <circle key={`${x}-${y}`} cx={x} cy={y} r="1.5" />),
            )}
            <circle cx="12" cy="12" r="1.5" />
          </svg>
        </button>
      )}
    </div>
  )
}

const speeds = [1, 2, 0.5]

function Timeline({ day, ready }: { day: string; ready: boolean }) {
  const position = days.findIndex((item) => item.day === day)
  const navigate = useNavigate()
  const { search } = useLocation()
  const [mode, setMode] = useState<'idle' | 'playing' | 'paused'>('idle')
  const [speed, setSpeed] = useState(0)
  const elapsed = useRef({ day, fraction: 0 })
  const ring = useRef<SVGCircleElement>(null)
  const playing = mode === 'playing'
  const duration = 2600 / speeds[speed]
  const [hover, setHover] = useState<number>()
  const focus = days[hover ?? position] ?? days[position]
  useEffect(() => {
    // Changing animation-duration would jump to a different point in the day.
    const animation = ring.current?.getAnimations()[0]
    if (animation) animation.playbackRate = speeds[speed]
  }, [speed, day, mode])
  useEffect(() => {
    if (!playing) return
    const pause = () => setMode('paused')
    const hide = () => {
      if (document.hidden) pause()
    }
    const focus = (e: FocusEvent) => {
      if (e.target instanceof Element && e.target.closest('dialog')) pause()
    }
    document.addEventListener('visibilitychange', hide)
    document.addEventListener('focusin', focus)
    return () => {
      document.removeEventListener('visibilitychange', hide)
      document.removeEventListener('focusin', focus)
    }
  }, [playing])
  useEffect(() => {
    if (elapsed.current.day !== day) elapsed.current = { day, fraction: 0 }
    const next = days[position + 1]
    if (!playing || !ready || !next) return
    primeEdition(next.day)
    const started = performance.now()
    const timer = window.setTimeout(
      () => {
        navigate(dayLink(next.day) + search, { replace: true, preventScrollReset: true })
        if (next.day === last) setMode('idle')
      },
      duration * (1 - elapsed.current.fraction),
    )
    return () => {
      clearTimeout(timer)
      elapsed.current.fraction = Math.min(
        1,
        elapsed.current.fraction + (performance.now() - started) / duration,
      )
    }
  }, [playing, day, position, ready, navigate, search, duration])
  const go = (i: number) => {
    setMode('idle')
    setHover(undefined)
    elapsed.current.fraction = 0
    navigate(dayLink(days[i].day) + search, { preventScrollReset: true })
  }
  const action = playing ? 'Pause' : mode === 'paused' ? 'Resume' : 'Replay'
  if (!focus) return null
  return (
    <>
      <Mast
        surprise={() => {
          const skip = 1 + Math.floor(Math.random() * (days.length - 1))
          go((position + skip) % days.length)
        }}
      />
      <section className="timeline" aria-label="Daily editions">
        <div className="steppers">
          <button
            className="round"
            disabled={!position}
            aria-label="Previous day"
            onClick={() => go(position - 1)}
          >
            <svg viewBox="0 0 20 20" width="18" aria-hidden="true">
              <path d="M12 4 6 10l6 6" />
            </svg>
          </button>
          <label className="date-pick">
            {dateName(day)} <span aria-hidden="true">⌄</span>
            <select
              aria-label="Choose archive day"
              value={position}
              onChange={(e) => go(+e.target.value)}
            >
              {days.map((d, i) => (
                <option value={i} key={d.day}>
                  {dateName(d.day)}
                </option>
              ))}
            </select>
          </label>
          <button
            className="round"
            aria-label="Next day"
            disabled={position === days.length - 1}
            onClick={() => go(position + 1)}
          >
            <svg viewBox="0 0 20 20" width="18" aria-hidden="true">
              <path d="m8 4 6 6-6 6" />
            </svg>
          </button>
        </div>
        <div className="scrub">
          <div className="ticks" onPointerLeave={() => setHover(undefined)}>
            <span
              aria-hidden="true"
              className="playhead"
              style={{ left: `${((position + 0.5) * 100) / days.length}%` }}
            />
            {days.map((d, i) => (
              <button
                key={d.day}
                tabIndex={-1}
                aria-hidden="true"
                className={i === position ? 'current' : ''}
                onPointerEnter={() => setHover(i)}
                onClick={() => go(i)}
              >
                <svg width="100%" viewBox="0 0 6 38" preserveAspectRatio="none">
                  <rect
                    x=".5"
                    y={36 - (33 * d.count) / maximum}
                    width="5"
                    height={2 + (33 * d.count) / maximum}
                    rx="1.5"
                  />
                </svg>
              </button>
            ))}
          </div>
          <div className="caption">
            <span>{dateName(days[0].day)}</span>
            <strong>
              {dateName(focus.day)} · {focus.count} {focus.count === 1 ? 'page' : 'pages'}
            </strong>
            <span>{dateName(last)}</span>
          </div>
        </div>
        <div className="transport">
          <button
            className="action play"
            data-mode={mode}
            disabled={days.length < 2}
            onClick={() => {
              if (!playing && day === last) go(0)
              setMode(playing ? 'paused' : 'playing')
            }}
          >
            <svg viewBox="0 0 28 28" width="26" aria-hidden="true">
              <circle cx="14" cy="14" r="12" />
              {mode !== 'idle' && (
                <circle
                  key={day}
                  ref={ring}
                  className="countdown"
                  cx="14"
                  cy="14"
                  r="12"
                  pathLength="1"
                  style={{
                    animationPlayState: playing && ready ? 'running' : 'paused',
                  }}
                />
              )}
              <path
                d={
                  playing
                    ? 'M9 8H12V20H9Z M16 8H19V20H16Z'
                    : 'M10 7L15 10.5V17.5L10 21Z M15 10.5L21 14V14L15 17.5Z'
                }
              />
            </svg>
            {action}
          </button>
          <button
            className="pace"
            disabled={days.length < 2}
            aria-label={`Playback speed: ${speeds[speed]}×. Change speed`}
            title="Change playback speed"
            onClick={() => setSpeed((speed + 1) % speeds.length)}
          >
            {speeds[speed]}×
          </button>
        </div>
      </section>
    </>
  )
}

function Headline({ p, day }: { p: Page; day: string }) {
  const [cursor, setCursor] = useState(27)
  const high = Math.max(1, ...p.series.map((n) => n ?? 0))
  const path = pathFor(p.series, 480, 135, high)
  const ratio = factor(p)
  const selected = p.series[cursor]
  return (
    <section className="headline lead-story" aria-label="Leading page">
      <div className="feature" key={day + p.slug}>
        <div className="kicker">
          <span className="dot" /> In focus <span>/</span> {p.topic}
        </div>
        <h2>
          <Link to={story(p)}>{p.title}</Link>
        </h2>
        <p>
          {p.context?.reason ? (
            <>Possible link: {p.context.reason}</>
          ) : (
            p.description || `${fmt(p.views)} views on ${dateName(day)}.`
          )}
        </p>
        <Link className="bright" to={story(p)}>
          Explore the story <span>↗</span>
        </Link>
      </div>
      <SpotArt topic={p.topic} key={p.topic} />
      <div className="signal">
        <div className="pair">
          <div>
            <strong>{fmt(p.views)}</strong> <span>views</span>
          </div>
          {ratio > 0 && <b>{multiple(p)} usual</b>}
        </div>
        <div className="wave">
          <svg
            viewBox="-7 -12 494 157"
            aria-label={`28 days of views for ${p.title}`}
            role="img"
            onPointerMove={(e) => {
              const b = e.currentTarget.getBoundingClientRect()
              setCursor(
                Math.max(
                  0,
                  Math.min(
                    27,
                    Math.round(((((e.clientX - b.left) / b.width) * 494 - 7) * 27) / 480),
                  ),
                ),
              )
            }}
            onPointerLeave={() => setCursor(27)}
          >
            <defs>
              <linearGradient id="wash" x1="0" y1="0" x2="0" y2="1">
                <stop stopColor="#bfff80" stopOpacity=".38" />
                <stop offset="1" stopColor="#bfff80" stopOpacity="0" />
              </linearGradient>
            </defs>
            {[0, 45, 90, 135].map((y) => (
              <path key={y} d={`M0 ${y}H480`} stroke="#ffffff30" strokeDasharray="3 5" />
            ))}
            {p.series.every((n) => n !== null) && (
              <path d={`${path}L480 135H0Z`} fill="url(#wash)" />
            )}
            <path d={path} stroke="#c5fc83" strokeWidth="3.4" strokeLinejoin="round" fill="none" />
            {p.series.map(
              (n, i) =>
                n !== null && (
                  <circle
                    key={i}
                    cx={(i * 480) / 27}
                    cy={135 - (135 * n) / high}
                    r={i === cursor ? 6 : 2.2}
                    fill={i === cursor ? '#ff704c' : '#c5fc83'}
                  />
                ),
            )}
          </svg>
          <input
            type="range"
            min={0}
            max={27}
            value={cursor}
            aria-label="Inspect daily views"
            aria-valuetext={`${dateName(offset(day, cursor - 27))}: ${selected ?? 'No data'}`}
            onChange={(e) => setCursor(+e.target.value)}
          />
        </div>
        <div className="caption">
          <span>{dateName(offset(day, -27))}</span>
          <strong>
            {selected === null ? 'Not recorded' : fmt(selected)} ·{' '}
            {dateName(offset(day, cursor - 27))}
          </strong>
        </div>
      </div>
    </section>
  )
}

function Board({ day, articles }: { day: string; articles: Page[] }) {
  const [params, setParams] = useSearchParams()
  const filter = params.get('topic') ?? ''
  const sort = params.get('sort') ?? 'extra'
  const [limit, setLimit] = useState(15)
  const topics = new Map<string, number>()
  for (const item of articles) topics.set(item.topic, (topics.get(item.topic) ?? 0) + 1)
  const set = (k: string, v: string) => {
    const next = new URLSearchParams(params)
    if (v) next.set(k, v)
    else next.delete(k)
    setParams(next, { replace: true })
    setLimit(15)
  }
  const score = sort === 'ratio' ? factor : sort === 'views' ? (p: Page) => p.views : gain
  const includes = (p: Page) =>
    filter === 'source'
      ? !!p.context
      : filter === 'follow'
        ? archive?.followups.includes(p.slug)
        : !filter || p.topic === filter
  const visible = articles.filter(includes).sort((a, b) => score(b) - score(a) || b.views - a.views)
  const lead = visible[0]
  const compare = visible.filter((v) => v.linked).slice(0, 2)
  return (
    <>
      {lead && <Headline p={lead} day={day} />}
      <section aria-label="Daily movers" className="ledger">
        <div className="pair">
          <h2>
            On the rise <sup>{visible.length}</sup>
          </h2>
          <div className="sort">
            <select aria-label="Rank by" value={sort} onChange={(e) => set('sort', e.target.value)}>
              <option value="extra">Most extra views</option>
              <option value="ratio">Biggest multiple</option>
              <option value="views">Most viewed</option>
            </select>
            {compare.length === 2 && (
              <Link
                className="action"
                to={`/compare?pages=${compare.map((p) => p.slug).join(',')}&day=${day}`}
              >
                Compare top two ↗
              </Link>
            )}
          </div>
        </div>
        <div className="filters">
          <button aria-pressed={!filter} onClick={() => set('topic', '')}>
            All topics
          </button>
          {[...topics]
            .sort((a, b) => b[1] - a[1])
            .map(([name, n]) => (
              <button
                aria-pressed={name === filter}
                key={name}
                onClick={() => set('topic', filter === name ? '' : name)}
              >
                {name} <small>{n}</small>
              </button>
            ))}
          {articles.some((p) => p.context) && (
            <button
              aria-pressed={filter === 'source'}
              onClick={() => set('topic', filter === 'source' ? '' : 'source')}
            >
              With sources ↗
            </button>
          )}
          {articles.some((p) => archive?.followups.includes(p.slug)) && (
            <button
              aria-pressed={filter === 'follow'}
              onClick={() => set('topic', filter === 'follow' ? '' : 'follow')}
            >
              Follow-ups ↗
            </button>
          )}
        </div>
        {!visible.length ? (
          <p>No matches in this edition. Try another day or clear the topic.</p>
        ) : (
          <>
            <div className="entry labels" aria-hidden="true">
              <span>#</span>
              <span>Article</span>
              <span>28 days</span>
              <span>Views</span>
              <span>Extra views</span>
              <span>vs usual</span>
              <span />
            </div>
            <ol>
              {visible.slice(0, limit).map((p, i) => (
                <li key={p.slug}>
                  <Link className="entry" to={story(p)}>
                    <span className="rank">{String(i + 1).padStart(2, '0')}</span>
                    <span className="entryTitle">
                      <b>{p.title}</b>
                      <small>
                        {p.topic}
                        {p.context ? ' · Source available' : ''}
                      </small>
                    </span>
                    <svg className="spark" viewBox="0 -2 108 35" aria-hidden="true">
                      <path
                        d={pathFor(p.series, 106, 30, Math.max(...p.series.map((n) => n ?? 0)))}
                        stroke="currentColor"
                        strokeWidth="2"
                        strokeLinejoin="round"
                        fill="none"
                      />
                    </svg>
                    <span className="views">{fmt(p.views)}</span>
                    <span className="increase">{p.usual === null ? '—' : `+${fmt(gain(p))}`}</span>
                    <span className="badge">{multiple(p)}</span>
                    <span className="go">↗</span>
                  </Link>
                </li>
              ))}
            </ol>
            {visible.length > limit && (
              <button className="action more" onClick={() => setLimit(limit + 15)}>
                Show {Math.min(15, visible.length - limit)} more ↓
              </button>
            )}
          </>
        )}
        <p className="fine">
          Extra views are the difference from a page’s recent usual level, adjusted for the weekday.
          Counts are pageviews, not unique people. Small baselines can make multiples look large.
        </p>
      </section>
    </>
  )
}

function Daily() {
  const { date = last } = useParams()
  const valid = days.some((d) => d.day === date)
  const { data, error, retry } = useEdition(valid ? date : '')
  // Retain the last complete board while reading the requested day. Never relabel
  // its numbers with the new date, even on a slow connection or a failed fetch.
  const [shown, setShown] = useState(data)
  if (data && data !== shown) setShown(data)
  const [params] = useSearchParams()
  const target = params.get('article')
  const member = target && data?.articles.find((p) => p.slug === target)
  if (member) return <Navigate replace to={story(member)} />
  if (!valid) return <Missing />
  return (
    <>
      <Timeline day={date} ready={!!data} />
      {!data && (
        <div className="edition-notice" role="status">
          {error ? (
            <button className="action" onClick={retry}>
              {error} Retry {dateName(date)}
            </button>
          ) : (
            <>Opening {dateName(date)}…</>
          )}
          {shown && <> Showing {dateName(shown.day)}.</>}
        </div>
      )}
      {shown && <Board day={shown.day} articles={shown.articles} />}
    </>
  )
}
function Missing() {
  return (
    <section className="paper">
      <h1>Not in this archive</h1>
      <Link to="/">Return to the latest edition</Link>
    </section>
  )
}
function Shell() {
  const { pathname, search } = useLocation()
  const [searching, setSearching] = useState<string[] | null>(null)
  useEffect(() => {
    const open = (e: KeyboardEvent) => {
      if (
        e.key === '/' &&
        !e.ctrlKey &&
        !e.metaKey &&
        !e.altKey &&
        !(e.target instanceof HTMLInputElement)
      ) {
        e.preventDefault()
        setSearching([])
      }
    }
    window.addEventListener('keydown', open)
    return () => window.removeEventListener('keydown', open)
  }, [])
  const section = pathname.startsWith('/d/') ? '/' : pathname
  useEffect(() => {
    window.scrollTo(0, 0)
    if (section === '/') document.title = 'd(wikipedia)/dt · Daily edition'
  }, [section])
  const pages = (new URLSearchParams(search).get('pages') ?? '').split(',').filter(slugOK)
  return (
    <>
      <a href="#content" className="skip">
        Skip to stories
      </a>
      <header>
        <div className="wrap pair">
          <Link className="brand" aria-label="d(wikipedia)/dt" to="/">
            <img width="38" height="38" src="/favicon.svg" alt="" />
            <span>d(wikipedia)/dt</span>
          </Link>
          {pathname === '/pulse' ? (
            <Link className="action site-link" to="/">
              ← Archive
            </Link>
          ) : archive?.pulse ? (
            <Link className="action solid site-link" to="/pulse">
              Watchlist<span> &amp; forecasts</span> ↗
            </Link>
          ) : null}
          <ThemeSwitch />
          <button
            className="search"
            onClick={() => setSearching([])}
            aria-label="Search the archive"
          >
            <svg
              viewBox="0 0 24 24"
              width="20"
              height="20"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              aria-hidden="true"
            >
              <circle cx="10" cy="10" r="7" />
              <path d="m15 15 6 6" />
            </svg>
            <b>Search</b> <span>the archive</span>
            <kbd>/</kbd>
          </button>
        </div>
      </header>
      <main id="content" className="wrap">
        <Suspense fallback={<p>Opening…</p>}>
          <Routes>
            <Route index element={<Daily />} />
            <Route path="d/:date" element={<Daily />} />
            <Route path="history" element={<History />} />
            <Route path="pulse" element={<Pulse />} />
            <Route path="accuracy" element={<Accuracy />} />
            <Route path="status" element={<Status />} />
            {['e/:id', 'a/:slug', 'compare'].map((route) => (
              <Route
                key={route}
                path={route}
                element={
                  <Reader
                    key={pathname + search}
                    compare={(items) => setSearching(items)}
                    pages={pages}
                  />
                }
              />
            ))}
            <Route path="*" element={<Missing />} />
          </Routes>
        </Suspense>
      </main>
      <footer className="wrap">
        <span>
          Independent archive · {days.length} editions through {last ? dateName(last) : '—'}
        </span>
        <a href="https://wikitech.wikimedia.org/wiki/Data_Platform/Data_Lake/Traffic/Pageviews">
          Wikimedia pageviews · CC0
        </a>
        {archive?.pulse && pathname !== '/accuracy' && pathname !== '/pulse' && (
          <Link to="/accuracy">Forecast accuracy</Link>
        )}
        <Link to="/status">Data status</Link>
        <a href="/feed.xml">RSS ↗</a>
      </footer>
      {searching && <Search close={() => setSearching(null)} comparing={searching} />}
    </>
  )
}
export default function App() {
  return (
    <BrowserRouter>
      <Shell />
    </BrowserRouter>
  )
}
