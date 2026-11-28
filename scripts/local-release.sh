#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
export WIKIPULSE_TEST_PORT="${WIKIPULSE_TEST_PORT:-4175}"
if [[ ! -f .env ]]; then
  export WIKIPULSE_CONTACT="${WIKIPULSE_CONTACT:-https://github.com/mariyamsiddiquee45-eng/wikipulse/issues}"
fi

uv sync --project pipeline --locked
npm ci --prefix web

uv run --locked --project pipeline ruff check pipeline
uv run --locked --project pipeline ruff format --check pipeline
(
  cd pipeline
  uv run --locked mypy
  uv run --locked pytest
)
WIKIPULSE_USE_FIXTURES=1 npm run check --prefix web
(
  cd web
  npm exec -- playwright install chromium firefox webkit
  npm run test:e2e
)

uv run --locked --project pipeline wikipulse benchmark-forecast --start 2024-01-01 --end 2024-12-31
WIKIPULSE_PUBLISH_INGEST_DAYS="${WIKIPULSE_PUBLISH_INGEST_DAYS:-58}" \
  WIKIPULSE_PUBLISH_WINDOW_DAYS="${WIKIPULSE_PUBLISH_WINDOW_DAYS:-30}" \
  scripts/publish-daily.sh --build-only
(
  cd web
  WIKIPULSE_VERIFY_LIVE=1 npm run test:e2e:chromium -- --grep 'live export'
)
exec npm run preview --prefix web -- --host 127.0.0.1 --port 4174 --strictPort
