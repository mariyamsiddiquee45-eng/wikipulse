# WikiPulse · d(wikipedia)/dt

WikiPulse tracks changes in English Wikipedia traffic. The reader ranks articles by excess views, compares up to three histories and shows how dated forecasts turned out. A Python batch job publishes a static React site. Readers need no account, API key or database connection.

Integrated into [mariyamsiddiquee45-eng/wikipulse](https://github.com/mariyamsiddiquee45-eng/wikipulse) from the self-hosted edition at [whomeNOme/wikipulse](https://github.com/whomeNOme/wikipulse). Independent of Wikimedia and Wikipedia.

## Forecast performance

Mean absolute error in daily views, rounded to one decimal. Lower is better. Each row uses the same observed targets for every model. The [benchmark](pipeline/src/wikipulse/challengers.py) gives each model 192 observations per article and scores 36 articles per cutoff across three horizons.

| Retrospective sample | Cutoffs | Scored counts | Copy last | Weekly ETS | N-HiTS | Chronos-Bolt tiny | TimesFM 2.5 200M | WikiPulse |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Wikimedia user traffic, Nov–Dec 2026 | 2 | 216 | 1,260.7 | 1,081.7 | 1,143.4 | 971.6 | 961.2 | **910.5** |
| Monash all agents, 2016–17 | 6 | 648 | 1,823.6 | 1,395.3 | 1,509.1 | 1,345.4 | **1,297.3** | 1,347.0 |

These samples informed development. They are not independent tests or evidence of future accuracy. The newer sample has only two cutoffs. In a [separate 640-article trial](pipeline/src/wikipulse/pulse_trial.py), the one-day model scored 618.7 MAE on 8,953 observed counts; its nominal 80% ranges covered 80.8%. None of these metrics measure breakout detection.

The watchlist forecasts counts 1, 3 and 7 days after issue using observations through the previous UTC day. Two LightGBM models estimate changes from the recent median and the latest count. Recent observed errors determine their weights. A separate ranker can decline to recommend any breakouts. `/accuracy` separates advance issues from historical replays and shows misses as well as hits.

## Run the reader locally

Use Node.js 24 and npm. The fixture build needs neither a Wikimedia contact nor a Python environment. It demonstrates the interface, not a live archive.

```sh
git clone https://github.com/mariyamsiddiquee45-eng/wikipulse.git
cd wikipulse
npm ci --prefix web
WIKIPULSE_USE_FIXTURES=1 npm run build --prefix web
npm run preview --prefix web -- --host 127.0.0.1 --port 4173 --strictPort
```

Open [localhost:4173](http://127.0.0.1:4173/). The preview server is for local use only.

## Self-host with real data

Use an unprivileged Linux account, persistent storage, Python 3.12, `uv`, Node.js 24, npm, Bash and `flock`. Run from the repository root. Install the web dependencies as above. Do not enable fixture mode for publication.

```sh
uv sync --project pipeline --locked
umask 077
cp -n .env.example .env
```

Set `WIKIPULSE_CONTACT` in `.env` to your own contact address. Export the public origin and an absolute release directory outside the checkout. Replace the example values. The publishing account must own the release directory; the HTTP server needs traversal permission on its parents.

```sh
export WIKIPULSE_SITE_URL=https://wiki.example.org
export WIKIPULSE_RELEASE_DIR=/srv/wikipulse-site
install -d -m 0755 "$WIKIPULSE_RELEASE_DIR" "$WIKIPULSE_RELEASE_DIR/releases"
scripts/publish-daily.sh --self-hosted
pipeline/.venv/bin/python -m wikipulse.releases audit "$WIKIPULSE_RELEASE_DIR"
```

The first collection downloads article histories and may take hours. If yesterday's ranking is unavailable, retry later. The publisher validates the build before switching `current`. Serve **only** `$WIKIPULSE_RELEASE_DIR/current` over HTTPS. Keep `.env`, `data/`, backups and release metadata private. Use an SPA fallback for routes, return 404 for missing data files and revalidate JSON. See the [Nginx example](docker/nginx.conf) for routing and security headers; change its document root and cache policy for your host.

For automatic checks every two hours, configure the same origin and paths in the service environment. Review the [service](scripts/wikipulse.service) and [timer](scripts/wikipulse.timer) before installing. The [operations runbook](docs/runbook.md#daily-watchlists) covers history backfills, monitoring, encrypted backups, recovery and rollback. Never overwrite an issued forecast to reflect a newer model.

## Reproduce the comparisons

The optional CPU benchmark downloads datasets and model weights. Use a separate workspace so the fixed benchmark roster cannot affect live collection. Set a Wikimedia contact in `.env` first. The [roster](notebooks/forward-cohort.json) contains only public article titles and sampling groups, not outcomes.

```sh
uv sync --project pipeline --locked --extra lab --extra benchmark
export WIKIPULSE_DATA_DIR="$(mktemp -d)"
mkdir -p "$WIKIPULSE_DATA_DIR/lab"
cp notebooks/forward-cohort.json "$WIKIPULSE_DATA_DIR/lab/"
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 OMP_NUM_THREADS=2
for task in panel forward challengers pulse_trial; do
  pipeline/.venv/bin/python -m "wikipulse.$task" || exit 1
done
printf 'Reports: %s/reports\n' "$WIKIPULSE_DATA_DIR"
unset WIKIPULSE_DATA_DIR
```

`challengers.json` records inputs, versions, per-horizon errors, rosters and traffic groups. `pulse-trial.json` records the longer-history trial. Upstream revisions and library versions can change results. See [methods](docs/methods.md) for selection and calibration limits.

## Development

```sh
(cd pipeline && uv run --locked ruff check . && uv run --locked ruff format --check . && uv run --locked mypy && uv run --locked pytest)
WIKIPULSE_USE_FIXTURES=1 npm run check --prefix web
(cd web && npx playwright install chromium && npm run test:e2e:chromium)
```

[Architecture](docs/architecture.md) · [Export contract](docs/data-contract.md) · [Labeling](docs/labeling.md) · [Notebooks](notebooks/) · [Data sources](docs/data-sources.md)

## Attribution and rights

Wikimedia analytics and Wikidata are CC0. Wikipedia extracts retain CC BY-SA 4.0 with source links. The historical sample uses [Godahewa et al., Monash Wikipedia Daily](https://doi.org/10.5281/zenodo.4656080) under CC BY 4.0, filtered to English articles, matched to [title identifiers](https://huggingface.co/datasets/mitansh77/web-traffic-time-series-forecasting) and converted to long format with missing cells omitted.

The upstream repository grants no software license. This integration preserves that status. Public visibility is not a general license to reuse or redistribute the code. Obtain permission from the rights holders for uses not otherwise authorized.
