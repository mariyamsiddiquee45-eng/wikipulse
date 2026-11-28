# Runbook

## Requirements

- Python 3.12 with uv 0.13 or newer.
- Node.js 24 with npm 11.
- About 10 GB of free disk for a five-year cache and tables.
- A real contact address for the Wikimedia User-Agent. Do not use the example value.

## Setup

```sh
cp .env.example .env
# edit WIKIPULSE_CONTACT
uv sync --project pipeline
npm ci --prefix web
uv run --project pipeline pre-commit install
uv run --project pipeline pre-commit install --hook-type commit-msg
```

Commands run from the repository root unless noted. The CLI is installed in
`pipeline/.venv` by `uv sync`.

## Backfill

Top pageviews and edit analytics for five years:

```sh
uv run --project pipeline wikipulse ingest --years 5 --no-require-edits
```

Edit analytics publish roughly two months late. `--no-require-edits` keeps a backfill from
failing on that expected gap; `run-daily` retries the edit source on later runs.

The backfill is idempotent and resumable: completed days are skipped, and a killed process
can be restarted. Edit analytics lag, so the newest days remain incomplete and are retried
on later runs.

A full local window, including candidate history, detection, clustering, and export:

```sh
scripts/backfill-local.sh 2026-08-29 2026-11-26 120 4
```

The script continues past expected missing top days or edit analytics, then fails only
when detection, clustering, or export cannot complete.

For a first local build, reduce the candidate cap to finish the history fetch sooner. The
export records a warning that coverage is partial, and a later run with the default cap
fills the remaining articles:

```sh
WIKIPULSE_MAX_CANDIDATES_PER_DAY=60 scripts/backfill-local.sh 2026-08-29 2026-11-26 120 4
```

Per-article history is fetched for candidates, not for all articles:

```sh
uv run --project pipeline wikipulse history --start 2026-11-23 --end 2026-11-25 --lookback 400
```

For the demo repository, a short window is enough:

```sh
uv run --project pipeline wikipulse ingest --start 2026-11-18 --end 2026-11-25
uv run --project pipeline wikipulse history --start 2026-11-23 --end 2026-11-25 --lookback 120
uv run --project pipeline wikipulse detect --start 2026-11-23 --end 2026-11-25
uv run --project pipeline wikipulse cluster --start 2026-11-23 --end 2026-11-25
uv run --project pipeline wikipulse export
```

## Daily run

```sh
uv run --project pipeline wikipulse run-daily --ingest-days 7 --window-days 3
```

It ingests missing days, refreshes candidate history, detects spikes, scores them if a model
exists, fetches summaries, clusters events, and validates the export. Source failures such as
late edit analytics or one failed article fetch are recorded as warnings and the export still
publishes. It exits non-zero only when no export can be built, and writes
`data/export/status.json`.

## Containers

The pipeline image uses a pinned base image and a non-root user. The
preview image serves the built site; it uses committed test fixtures unless a real export is
present when the image is built.

```sh
cp .env.example .env
docker compose build
docker compose run --rm pipeline run-daily
docker compose up preview
```

The preview is at http://localhost:8080. Image sizes are printed by the CI docker job.

## Labels and classifier

Review spikes in the terminal, one at a time, with a sparkline, features and the article URL.
The class definitions and session rules are in `docs/labeling.md`.

```sh
uv run --project pipeline wikipulse label --count 20 --labeler your-name
```

The loop resumes by skipping already labeled spike ids. At least 300 labels are required
before training:

```sh
uv run --project pipeline wikipulse train --model both
uv run --project pipeline wikipulse classify --start 2026-11-23 --end 2026-11-25
```

Training writes `data/models/classifier.joblib`, metadata and a markdown report under
`data/reports/`. The Methods page reads the exported metrics, not the training files.

## Local site

```sh
npm run dev --prefix web
```

This copies `data/export` to `web/public/data`, generates the synchronous bootstrap and
serves the app. A build without an export fails; set `WIKIPULSE_USE_FIXTURES=1` to build the
committed test fixtures instead.

Production preview:

```sh
npm run build --prefix web
npm run preview --prefix web
```

## Local verification

After a real export, run every gate against that export:

```sh
scripts/verify-local.sh
```

It runs the Python checks, the production web build against the validated export, the live
export browser test, Lighthouse, and prints the manifest and status summary.

## Local release check

Run `scripts/local-release.sh` in a terminal with network access. It installs the locked
dependencies and browser binaries, runs the standard fixture checks, evaluates the yearly
forecast, and builds a fresh 30-day archive. It then checks the real export in Chromium
and starts the local preview at `http://127.0.0.1:4174`. The browser checks use port 4175
so they can run while an older preview is open on port 4173.

Configure `WIKIPULSE_CONTACT` in `.env` for the data fetch. When there is no `.env` or
environment override, the local script uses the public project issue tracker as contact
information. To refresh a verified local build, run
`scripts/publish-daily.sh --build-only` in the prepared environment.

## Deploy to Cloudflare Pages

One-time project creation, direct upload:

```sh
npx wrangler pages project create wikipulse --production-branch main
```

Set the following on the publishing host.

- `WIKIPULSE_CONTACT` in the repository's `.env` for Wikimedia requests.
- `WIKIPULSE_PAGES_PROJECT` in the scheduled job environment.
- `WIKIPULSE_SITE_URL` to the public HTTPS origin for the sitemap, canonical URLs, social
  cards, and feed links.
- A preinstalled Wrangler CLI authenticated to the Pages project. Use a project deployment
  credential stored in the host's secret store.

Install the locked Python and web dependencies before scheduling. The command below holds
a lock over the data directory, runs the pipeline, checks the latest UTC export and its
hashes, builds the site, checks links, then deploys. Failed runs leave the hosted release
available. The job uses persistent storage for DuckDB and the Wikimedia cache.

```sh
scripts/publish-daily.sh --build-only
scripts/publish-daily.sh
```

`--build-only` verifies the same publication inputs and generates `web/dist`. For a custom
data directory, export the absolute `WIKIPULSE_DATA_DIR` in the job environment.

## Schedule

Example daily schedule in UTC. Set credentials and the project in the job environment,
and create the log directory before enabling the schedule.

```cron
CRON_TZ=UTC
30 10 * * * /srv/wikipulse/scripts/publish-daily.sh >> /srv/wikipulse/data/publish.log 2>&1
```

For a first 30-day release, set `WIKIPULSE_PUBLISH_INGEST_DAYS=58` and
`WIKIPULSE_PUBLISH_WINDOW_DAYS=30` on the initial run. The additional 28 days provide rank
history for selecting candidates. The regular schedule only refreshes the recent window.

Monitor exit status and the public `/data/manifest.json` date. After an extended interruption,
backfill the missing interval before resuming regular publication.

## Forecast benchmark

```sh
uv run --project pipeline wikipulse benchmark-forecast --start 2024-01-01 --end 2024-12-31
```

The benchmark writes `data/reports/forecast.json`. A later export includes its summary on
Methods. The JSON report records the cohort, range, data hash, baseline comparison, error
by traffic band, and largest misses.

## Stale data

The site compares `manifest.data_through` to the browser clock and shows a banner after 48
hours. `status.json` also records the last run, its success and warnings. Check both when a
deployment looks empty.

## Troubleshooting

- `MissingContactError`: set `WIKIPULSE_CONTACT` in `.env` to a real address.
- Edit analytics absent: expected for roughly the last two months; the day stays retryable.
- Article page falls back to Wikipedia: the export article cap was reached, or the article
  never spiked in the exported period.
- Export refused: a schema or the 150 KB gzip day budget failed. The previous published
  export is left intact.
- Lighthouse CLS above budget: run `npm run data` so the bootstrap is regenerated before the
  build.
