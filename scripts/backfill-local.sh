#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

if [[ $# -lt 2 ]]; then
  echo "Usage: $0 START END [LOOKBACK_DAYS] [WORKERS]" >&2
  echo "Example: $0 2026-08-29 2026-11-26 120 4" >&2
  exit 2
fi

start=$1
end=$2
lookback=${3:-400}
workers=${4:-4}

optional() {
  if ! "$@"; then
    echo "warning: continuing after failure: $*" >&2
  fi
}

optional uv run --project pipeline wikipulse ingest --start "$start" --end "$end" --no-require-edits
optional uv run --project pipeline wikipulse history \
  --start "$start" --end "$end" --lookback "$lookback" --workers "$workers"
uv run --project pipeline wikipulse detect --start "$start" --end "$end"
# Detected spikes add watchlist candidates; fetch their history and refresh detection.
optional uv run --project pipeline wikipulse history \
  --start "$start" --end "$end" --lookback "$lookback" --workers "$workers"
uv run --project pipeline wikipulse detect --start "$start" --end "$end"
uv run --project pipeline wikipulse cluster --start "$start" --end "$end" --workers "$workers"
uv run --project pipeline wikipulse export
