import { useState, type FormEvent } from 'react'
import { Link, NavLink, Outlet, useNavigate } from 'react-router-dom'
import { useManifest } from '../data/hooks'
import { formatDate, isStale, searchPath } from '../lib/format'
import { LogoMark, SearchIcon } from './icons'

function StaleBanner() {
  const manifest = useManifest()
  if (manifest.status !== 'ready') return null
  const through = manifest.data.data_through
  if (!isStale(through)) return null
  return (
    <div className="container">
      <p className="notice" role="status">
        {through
          ? `Data is current through ${formatDate(through)} UTC. A newer complete day is pending.`
          : 'No complete Wikimedia pageview day is available yet.'}{' '}
        <Link to="/status">Publication status</Link>
      </p>
    </div>
  )
}

export function Layout() {
  const navigate = useNavigate()
  const [query, setQuery] = useState('')

  function submit(event: FormEvent) {
    event.preventDefault()
    const trimmed = query.trim()
    if (trimmed) navigate(searchPath(trimmed))
  }

  return (
    <>
      <a className="skip-link" href="#main-content">
        Skip to content
      </a>
      <header className="site-header">
        <div className="container header-inner">
          <Link className="brand" to="/">
            <LogoMark className="brand-mark" />
            WikiPulse
          </Link>
          <nav className="site-nav" aria-label="Main">
            <NavLink to="/" end>
              Today
            </NavLink>
            <NavLink to="/archive">Archive</NavLink>
            <NavLink to="/methods">Methods</NavLink>
            <NavLink to="/about">About</NavLink>
          </nav>
          <form className="header-search" role="search" onSubmit={submit}>
            <label className="visually-hidden" htmlFor="site-search">
              Search articles
            </label>
            <input
              id="site-search"
              name="q"
              type="search"
              placeholder="Search articles"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
            <button className="search-submit" type="submit" aria-label="Search">
              <SearchIcon />
            </button>
          </form>
        </div>
      </header>
      <StaleBanner />
      <main id="main-content" className="page-main">
        <div className="container">
          <Outlet />
        </div>
      </main>
      <footer className="footer">
        <div className="container footer-grid">
          <div>
            <p>WikiPulse shows daily pageview jumps on English Wikipedia, grouped into events.</p>
            <p>
              Pageview and edit data from Wikimedia (CC0). Article text CC BY-SA 4.0, linked to its
              source.
            </p>
          </div>
          <div>
            <p>
              <Link to="/methods">Methods</Link> · <Link to="/status">Status</Link> ·{' '}
              <Link to="/about">About</Link> · <Link to="/privacy">Privacy</Link> ·{' '}
              <a href="/feed.xml">Feed</a>
            </p>
            <p>Not affiliated with Wikipedia or the Wikimedia Foundation.</p>
          </div>
        </div>
      </footer>
    </>
  )
}
