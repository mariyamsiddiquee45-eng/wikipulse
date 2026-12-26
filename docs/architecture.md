# Architecture

WikiPulse has two halves: a Python batch pipeline and a static React site. There is no
runtime server of our own.

```
Wikimedia APIs
      |
      v
pipeline ingest -> cache + DuckDB -> candidates -> history
      |                                  |
      v                                  v
   features -> rule detector -> spikes -> classifier -> events
                                              |            |
                                              v            v
                                          schemas -> JSON export -> Cloudflare Pages
                                                                     |
                                                                     v
                                                                 React app
```

## Pipeline

- `client.py` handles Wikimedia API requests. It sends `WikiPulse/<version> (<contact>)`,
  caches every response by request key, waits between requests, and backs off on 429 and
  5xx with a hard retry cap. Completed past days are immutable.
- `ingest.py` writes top pageviews and daily edit analytics. A day is complete only when
  both sources are present. Edit analytics publish about two months late, so recent days
  stay retryable instead of being marked complete with zero edits.
- `candidates.py` selects new entrants to the top 1000, large rank movers and the recent
  spike watch list. History is fetched only for those articles.
- `features.py` computes the robust baseline, z-score, STL residual, year-over-year ratio,
  spike shape and rank features. Missing days are excluded, never imputed.
- `classifier.py` trains and evaluates logistic regression and LightGBM with expanding
  time windows. Without enough human labels, export uses the rule-based score.
- `summaries.py` fetches the plain-text Wikipedia extracts shown alongside measurements.
- `events.py` groups same-day spikes by title overlap, keeps singletons, and names each
  group after its highest-scoring member.
- `forecast.py` evaluates next-day views with disjoint train, validation, calibration, and
  holdout periods. Forecast evaluation does not drive the published spike detector.
- `pulse.py` freezes daily watchlists. `pulse_model.py` forecasts counts and ranks
  potential breakouts separately. `league.py` scores challengers against the
  original count predictions once all three horizons have observed results.
- `automation.py` schedules work independently of the web server. `timeline.py`
  tracks modern rankings and legacy desktop counts separately. `releases.py`
  verifies static files and switches the served release atomically.
- `export.py` builds a staging directory, validates every document against `schemas/`,
  enforces the day-file gzip budget, hashes every file, and only then replaces the
  published export.

## Storage

DuckDB holds the working set; Parquet snapshots are written beside it.

| Table | Key | Purpose |
| --- | --- | --- |
| `top_daily` | day, article | top 1000 pageviews |
| `article_daily` | day, article | per-article user views |
| `edits` | day, article | daily top-100 edited pages |
| `article_meta` | article | title, description, extract, URL |
| `days` | day | completeness and failure note |
| `processed_days` | day | days that completed spike grouping, including no-event days |
| `spikes` | spike_id | detected features and scores |
| `events` | event_id | clustered events and members |
| `runs` | run_id | start, finish, counts, failures |

Raw responses live under `data/cache/`. DuckDB, Parquet, models, reports and
exports all stay under `data/`. Nothing under `data/` is committed.

## Frontend

Vite builds a React app with route-level chunks. The first paint of the home page is
bootstrapped from `data/bootstrap.js`, a generated synchronous copy of the manifest and the
latest day, so the ranked list does not appear after a layout shift. Every other route
fetches its JSON on demand.

Data files live under `/data/` on the same origin. The manifest drives cache busting and
the archive scrubber. Search is sharded by the first two characters of the slug and indexed
by title and description in the browser.

The reader offers light and black themes. Watchlist charts distinguish observations
from expected counts and intervals. The accuracy page separates retrospective
comparisons from forecasts recorded before their targets.

The build writes a route-specific HTML copy for every published day and event and up to
5,000 article pages, with its title, description, canonical URL, and social metadata. The
React app remains client-rendered. The same build writes an RSS feed for recent events and a
`404.html` fallback. Prerendered routes count toward the host file limit, so a five-year
archive needs object storage before it can stay on the free plan.

## Hosting and security

- Serve the verified `current` release from a static host, or upload `web/dist`
  directly to Cloudflare Pages. Never serve the working directory.
- `web/public/_headers` sets CSP without `unsafe-inline`, clickjacking protection, a
  restrictive permissions policy, immutable hashed assets and short JSON caching.
- No CORS headers are added; all data is same-origin.
- The site makes no third-party requests. Fonts are system or self-hosted.

## Budget

- Target host: about 8 GB RAM, dual-core i3, no GPU.
- The pipeline targets a CPU-only host with a 4 GB peak memory budget.
- Incremental daily compute target: under 15 minutes excluding rate-limit waits.

## Repository map

```
pipeline/  Python package, tests and fixtures
web/       React app, unit, browser and visual tests, test data
schemas/   JSON Schemas, the export contract
docs/      this file, methods, runbook, data contract
labels/    labels.csv
scripts/   repository helpers
docker/    pipeline and preview images
```
