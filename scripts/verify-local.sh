#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
export WIKIPULSE_REQUIRE_EXPORT=1
export WIKIPULSE_MAX_STALENESS_DAYS="${WIKIPULSE_MAX_STALENESS_DAYS:-3}"
export WIKIPULSE_SITE_URL="${WIKIPULSE_SITE_URL:-http://127.0.0.1:4173}"

(
  cd pipeline
  uv run ruff check .
  uv run ruff format --check .
  uv run mypy
  uv run pytest
)

npm run check --prefix web
(
  cd web
  WIKIPULSE_VERIFY_LIVE=1 npx playwright test --project=chromium --grep 'live export'
  npx lhci autorun
)

echo
echo "Archive:"
jq '{data_through, first_day, last_day, counts}' data/export/manifest.json
echo
echo "Status:"
jq '{ok, data_through, warnings}' data/export/status.json
