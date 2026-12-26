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

## Daily watchlists

Run from the repository root with Python 3.12, locked pipeline dependencies, Node 24
and `npm ci --prefix web`. Set `WIKIPULSE_CONTACT` in `.env` to a real contact for
Wikimedia requests. Keep `data/` on a persistent disk. `WIKIPULSE_DATA_DIR` must
point at the same absolute path for collection and build. Never expose this folder
or `.env` through the web server.

```sh
# Local collection, forecast, checks and web/dist build. No upload.
scripts/publish-daily.sh --build-only
```

The command holds a single writer lock. It checks yesterday's UTC ranking first.
A new eligible date updates daily counts and issues a watchlist. The additional
archive training starts after 42 processed days; human classification requires
a previously trained local classifier. Prefer seeding the host with a consistent
copy of the existing private `data/` while the writer is stopped. For a slower host, set
`WIKIPULSE_MAX_CANDIDATES_PER_DAY` and `WIKIPULSE_CANDIDATE_HISTORY_DAYS` in `.env` to
bound candidate history fetches. For a self-hosted site, a sample systemd
service and timer in `scripts/` target an unprivileged `wikipulse` user with the
project at `/srv/wikipulse`. Adjust paths and tool locations for your host before
installing. Use `--build-only` for a local build. Use `--self-hosted` with
`WIKIPULSE_SITE_URL` and an absolute `WIKIPULSE_RELEASE_DIR` to stage a validated
copy of `web/dist` and atomically switch the `current` symlink inside that location.
Serve only `current`. Keep prior releases for rollback and prune after backups.
Before the first scheduled run, create the release root and its `releases/`
subdirectory with traversal permission for the web server. The service deliberately
uses a private umask. For example, as the service account with a writable parent:
`install -d -m 0755 "$WIKIPULSE_RELEASE_DIR" "$WIKIPULSE_RELEASE_DIR/releases"`.
Keep the separate working data directory private.
Configure the HTTPS server with `try_files $uri $uri/ /index.html`, revalidate
`/data/` JSON on every request, and monitor the timer, latest issue and disk space.

The timer checks at 00:15, 02:15, …, 22:15 UTC. It does not measure hourly traffic.
`issue` uses the machine clock, never a provided publication date. With Monday's
complete counts, Tuesday's issue predicts Wednesday, Friday and the following
Tuesday. Predictions are made before the target day begins. `issuedAt` records
when the model finished, not when an external host first served the file.
An unavailable ranking or insufficient coverage stops the build rather than
advancing the issue date; just after midnight UTC the previous day's ranking is
often not published yet, so the timer retries later. Never silently promote a
replay to a real issue.

```sh
# One local check, including scores when yesterday's ranking is delayed.
scripts/collect-forecasts.sh
# Or keep running in the foreground, rechecking at even UTC hours plus 15 minutes.
scripts/collect-forecasts.sh --watch
# Update results only, including upgrading an existing ledger before its first build.
pipeline/.venv/bin/python -m wikipulse.pulse score
```

For unattended **local** collection without deployment, use the user timer instead
of `--watch`. This assumes the default `data/` location and a persistent user
manager. From a fresh user setup at the repository root:

```sh
mkdir -p "$HOME/.config/wikipulse" "$HOME/.config/systemd/user"
ln -s "$PWD" "$HOME/.config/wikipulse/project"
cp scripts/wikipulse-collect.{timer,service} "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now wikipulse-collect.timer
systemctl --user list-timers wikipulse-collect.timer
journalctl --user -u wikipulse-collect.service
```

A sleeping machine or stopped user manager can miss dates; recovery never invents
forecasts. The collector writes data, not a website. Run `npm run build --prefix web`
to refresh a local `/accuracy` page. Use the full publisher instead for online
updates. Measure at least 60 scored days and aim for 90 actual issue dates.
The publication check compares each scored projection to the original file.
Back up `public/original/` as well as `ledger/`. If an indexed original
goes missing, restore the matching file from backup before restarting.
Digests detect changed bytes,
not the time a third party first saw them. Preserve independent dated releases
if external proof of publication is required.

For the optional retrospective comparison, use the local `panel` and `forward`
datasets from the README. This downloads pinned weights on first use. Do not
install the optional models on the collector just to serve the report.

```sh
uv sync --project pipeline --locked --extra lab --extra benchmark
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 OMP_NUM_THREADS=2
pipeline/.venv/bin/python -m wikipulse.challengers
pipeline/.venv/bin/python -m wikipulse.pulse_trial
npm run build --prefix web
```

`data/reports/challengers.json` contains the trial settings, versions, per-cutoff
rosters, traffic tiers, horizons and scores. The build publishes only the settings
and aggregate errors for each dataset. `pulse-trial.json` is the separate two-year
training comparison and is not part of the advance score.

The watch pool includes the latest 40 eligible top articles and up to 200 others.
Put one optional Wikipedia title per line in `data/pulse/watch.txt` to prioritize
pages outside the current rankings. The remaining slots use the frozen cohort if
present and otherwise earlier rankings. Editions include additional recent spikes
for context without treating them as forecast picks. Back up `data/pulse/` including
`attention.duckdb`, the original `ledger/` files and dated evidence. Scores live
in separate `public/` projections. Missing counts stay unresolved. Re-running the
same day does not change the predictions. The collector uses the last observed
count to catch up and fetches due results even for pages no longer in the pool.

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

## Unattended local operation

Use Linux with a running systemd user manager, GnuPG, a real contact in `.env`,
the locked web dependencies and the benchmark environment described above. The
full local profile replaces the forecast-only timer installed from this checkout.
Use the `.venv` executable directly; plain `uv run` can remove optional models.
Use absolute paths in `~/.config/wikipulse/local.env` for any overrides.

```sh
scripts/local-automation.sh start
scripts/local-automation.sh status
journalctl --user -u 'wikipulse-local@*.service' -n 30
# Stop new jobs; let any current writers finish.
scripts/local-automation.sh stop
```

Timers wake every 15 minutes. Daily checks are due at even UTC hours plus
15 minutes, backups once per UTC date, benchmarks every seven days. A failed,
interrupted or locked job remains eligible. The history worker runs each wake,
up to 24 rankings and 10 histories. The local profile reserves 256 MiB per
desktop hour before starting a download, up to 1,024 MiB per UTC day. It pauses
under load or near the disk reserve. A stopped user manager or sleeping computer
cannot run checks. An always-on host is needed for continuous collection.

`data/operations/health.json` and journal alerts are private. The monitor checks
served dates independently of job success. To send changes, daily reminders and
recoveries, configure `WIKIPULSE_ALERT_URL` for an HTTPS endpoint accepting a
JSON `text` field. Keep this out of the frontend and source control. Use an
external uptime check as well: a powered-off machine cannot report its own outage.

A damaged job receipt triggers an alert and a fresh check. Invalid download
reservations stop that queue instead of granting more bandwidth. Restore
`data/operations/legacy-budget.json` from a trusted copy or wait until the next
UTC day and move the damaged file aside with the history worker stopped.
Never reset the forecast ledger. The next scheduled publication checks the
live release for changed or missing files even when its inputs are unchanged.
To check it without switching releases:

```sh
pipeline/.venv/bin/python -m wikipulse.releases audit "$HOME/.local/share/wikipulse/releases"
```

Backups live in `~/.local/share/wikipulse/backups` by default. Store a copy of
`~/.config/wikipulse/recovery.key` securely **away from the backup**. Same-disk
backups do not protect against disk failure. A mounted backup destination can
be configured via `WIKIPULSE_BACKUP_DIR`. The seven most recent encrypted archives
are retained. Restore to a new directory; never restore over a running collector.
Reinstall cached pretrained weights separately. Request caches, symlinks,
downloadable model weights, older backups and public releases are not restored.

```sh
py=pipeline/.venv/bin/python
releases="$HOME/.local/share/wikipulse/releases"
"$py" -m wikipulse.recovery restore "$archive" "$new_data" --secret "$HOME/.config/wikipulse/recovery.key"
"$py" -m wikipulse.releases rollback "$releases"
"$py" -m http.server 4180 --bind 127.0.0.1 --directory "$releases/current"
```

On migration, verify the restore, keep one collector active and point it at the
restored directory. Never serve the private data directory. Before a manual
rollback stop the daily timer and wait for active writes to finish. A subsequent
new publication replaces that rollback.

For an optional **separate raw mirror** on a provisioned multi-terabyte volume,
set `WIKIPULSE_MIRROR_DIR` outside `data/` and enable `wikipulse-local@mirror.timer`.
It alternates between the earliest missing desktop dump (December 2007 onward)
and newest human pageview file (May 2015 onward), retaining source files and
receipts, not training on a mixture of definitions. One compressed file per pass,
2,048 MiB of reservations per day by default, plus small index files. The public
reader uses the July 2015 API boundary. A ranking is not an all-article dump.
Provision storage and raise the budget before attempting rapid backfill.

Live trials use only frozen advance counts. A challenger needs 60 supported
issue days in the last 90 mature issues, coverage of at least 80% on those days,
1,000 paired counts, 5% lower mean absolute error, wins on 60% of the days and
no loss over 5% in any horizon or topic with 30 counts. Missing forecasts use
the base estimate. Selection runs weekly after initial qualification. Five days
of >10% worse error in a week and >10% worse weekly error trigger rollback;
a changed recipe also returns to the base model. Count changes do not change
breakout selections. Replays and historical benchmarks cannot trigger a switch.

### Prepare split hosting without uploading

```sh
pipeline/.venv/bin/python -m wikipulse.distribution "$releases/current" data/deployments \
  --origin https://data.example.org --tunnel-host reader.example.org
```

Use real domains when hosting is authorized. The versioned output contains
`objects/` for an R2 public bucket behind the data domain and `frontend/` for
Vercel CLI. Upload objects with correct MIME types first, verify the release,
then deploy **only** `frontend/`. Rewrites pin requests to that version. Retain
objects referenced by past deployments. Alternatively use the generated
`ingress.yml` rules with a named Cloudflare Tunnel to an HTTP server bound to
loopback serving only `current`; include tunnel credentials separately. Never
map the monitor, database, backup or private working directory into public DNS.
The local scheduler changes only local releases, not Vercel or R2.

## Schedule

On the prepared Linux host, set absolute data and release paths, the public
HTTPS origin, contact and the executable `PATH` for `uv`, Node and npm in
`/srv/wikipulse/.env`. The `wikipulse` user needs write access to data, build
and release directories. Keep private data and secrets outside the web root.
Check disk and bandwidth before enabling the hourly dump queue.

```sh
# Local: a single scheduled pass. No installation or upload.
scripts/publish-daily.sh --build-only --scheduled

# Host only: after testing the above as the service user and configuring HTTPS.
sudo install -m 0644 scripts/wikipulse.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now wikipulse.timer
sudo systemctl start wikipulse.service
systemctl list-timers wikipulse.timer
journalctl -u wikipulse.service -n 50
```

A late ranking (404) keeps the previous release. The next check retries. A ready
date reuses the validated export and existing issue, checking outstanding scores.
The site rebuilds on a changed daily export or score, or if the previous build
failed. Schedule `pipeline/.venv/bin/python -m wikipulse.automation history`
independently of that service. New history appears on the next build.
Stop with `sudo systemctl disable
--now wikipulse.timer`; allow any active writer to finish before copying data.

`WIKIPULSE_ARCHIVE_DAYS=120` is the modern ranking budget per pass. Recent dates
come first, stopping at 2015-07-01. `WIKIPULSE_ARCHIVE_HISTORIES=20` adds up to
20 article histories per pass, five leaders per day, using the prior 28 days.
`WIKIPULSE_ARCHIVE_LEGACY_HOURS=2` budgets old compressed dumps. First complete
2007-12-09, then work backwards from 2015-06-30. Each queue can be paused with
zero. Missing older rankings retry after seven days; missing desktop dates after
30. `WIKIPULSE_ARCHIVE_RESERVE_MB=4096` protects free space; hourly checkpoints
need additional headroom. Monitor free space for the build and releases too.

Detailed counts are slower than ranking downloads. The default legacy allowance
permits at most four more hourly files per real day, not years in a few days.
Avoid unbounded downloads:
the raw collection is terabytes. Back up `data/timeline/` to preserve progress.
Only its `public/` rankings and index go to the reader. For a bounded sample,
with the timer stopped:

```sh
WIKIPULSE_ARCHIVE_DAYS=2 WIKIPULSE_ARCHIVE_HISTORIES=1 WIKIPULSE_ARCHIVE_LEGACY_HOURS=1 \
  uv run --locked --project pipeline python -m wikipulse.timeline \
  --through 2015-07-02 --legacy-day 2007-12-09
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
