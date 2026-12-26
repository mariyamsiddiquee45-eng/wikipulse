#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
export WIKIPULSE_DATA_DIR="${WIKIPULSE_DATA_DIR:-$PWD/data}"
export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1

if (( $# > 1 )) || { (( $# == 1 )) && [[ "$1" != --watch ]]; }; then
  printf 'Expected no argument or --watch\n' >&2
  exit 2
fi

mkdir -p -- "$WIKIPULSE_DATA_DIR"

collect() (
  exec 9>"$WIKIPULSE_DATA_DIR/publish.lock"
  flock -n 9 || return 1
  pipeline/.venv/bin/python -m wikipulse.pulse collect
)

if [[ "${1:-}" == --watch ]]; then
  while true; do
    if ! collect; then
      printf 'Forecast collection failed; retaining the scheduled check.\n' >&2
    fi
    now=$(date -u +%s)
    next=$(( now / 7200 * 7200 + 900 ))
    if (( next <= now )); then
      next=$(( next + 7200 ))
    fi
    sleep $(( next - now ))
  done
else
  collect
fi
