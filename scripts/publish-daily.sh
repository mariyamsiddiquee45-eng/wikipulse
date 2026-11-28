#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
export WIKIPULSE_DATA_DIR="${WIKIPULSE_DATA_DIR:-$PWD/data}"
export WIKIPULSE_REQUIRE_EXPORT=1
mkdir -p -- "$WIKIPULSE_DATA_DIR"
exec 9>"$WIKIPULSE_DATA_DIR/publish.lock"
flock -n 9

if [[ "${1:-}" != "--build-only" ]]; then
  : "${WIKIPULSE_PAGES_PROJECT:?Set WIKIPULSE_PAGES_PROJECT to the Cloudflare Pages project}"
  : "${WIKIPULSE_SITE_URL:?Set WIKIPULSE_SITE_URL to the public HTTPS origin}"
  command -v wrangler >/dev/null
fi

uv run --locked --project pipeline wikipulse run-daily \
    --ingest-days "${WIKIPULSE_PUBLISH_INGEST_DAYS:-35}" \
    --window-days "${WIKIPULSE_PUBLISH_WINDOW_DAYS:-7}"
npm run build --prefix web
npm run check:links --prefix web

if [[ "${1:-}" != "--build-only" ]]; then
  wrangler pages deploy web/dist --project-name "$WIKIPULSE_PAGES_PROJECT" --branch main
fi
