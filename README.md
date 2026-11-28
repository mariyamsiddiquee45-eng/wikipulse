# WikiPulse

Daily English Wikipedia pageview spikes, grouped by related articles.

A Python pipeline collects Wikimedia pageviews and publishes a daily archive to a CDN.
The public dashboard provides ranked spikes, daily history, and an explanation of the
measurements. It requires no account and uses no cookies or analytics.

Not affiliated with Wikipedia or the Wikimedia Foundation.

## Status

The repository ships committed fixtures only; generated archives are not committed. A local
production-style build uses real Wikimedia data through `scripts/backfill-local.sh`, which
publishes coverage gaps, partial candidate caps, and non-blocking source failures in
`status.json`. The event classifier remains experimental. The forecast benchmark reports
comparisons against simple baselines from a date-held-out test period.

## Layout

```
pipeline/   Python package (src/wikipulse) and tests
web/        Vite, React, TypeScript app, unit, browser and visual tests
labels/     labels.csv, the only committed data
docs/       architecture, methods, runbook, data contract, sources
schemas/    JSON Schemas, the source of truth for exported data
scripts/    repository helpers
docker/     pipeline and preview images
data/       generated, gitignored
```

## Quickstart

Requirements: Python 3.12 with uv, Node.js 24 with npm.

```sh
cp .env.example .env
# set WIKIPULSE_CONTACT to a real address

uv sync --project pipeline
npm ci --prefix web

# build the demo window (see docs/runbook.md for the full five years)
uv run --project pipeline wikipulse ingest --start 2026-11-18 --end 2026-11-25 --no-require-edits
uv run --project pipeline wikipulse history --start 2026-11-23 --end 2026-11-25 --lookback 120
uv run --project pipeline wikipulse detect --start 2026-11-23 --end 2026-11-25
uv run --project pipeline wikipulse cluster --start 2026-11-23 --end 2026-11-25
uv run --project pipeline wikipulse export

npm run dev --prefix web
```

Local builds use test fixtures when an export is unavailable. The production publication
command requires a fresh, validated Wikimedia export.

## Checks

```sh
cd pipeline
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
uv run pip-audit --skip-editable

cd ../web
npm run check
npx playwright test

# Without a real export, build the committed fixtures explicitly.
WIKIPULSE_USE_FIXTURES=1 npm run check
npx lhci autorun
```

Lighthouse on the built home page: performance 1.0, accessibility 1.0, LCP about 250 ms,
CLS 0, about 154 KB of script transferred.

## Data and attribution

Pageview and edit data come from the Wikimedia Analytics API and are CC0. Article extracts
come from Wikipedia and are CC BY-SA 4.0; the site attributes and links them. No Wikipedia
logos, marks, or article images are used.

See `docs/data-sources.md` for the verified endpoints and response shapes, and
`docs/methods.md` for what is measured and what is still missing.

## Deployment

Direct upload to Cloudflare Pages. See `docs/runbook.md`.

```sh
WIKIPULSE_PAGES_PROJECT=wikipulse scripts/publish-daily.sh
```

## Containers

```sh
docker compose build
docker compose run --rm pipeline run-daily
docker compose up preview
```

The pipeline image uses a pinned base image and a non-root user.

## License

No license is granted for this repository. Third-party content keeps its own terms.
