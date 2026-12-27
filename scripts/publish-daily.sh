#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
export WIKIPULSE_DATA_DIR="${WIKIPULSE_DATA_DIR:-$PWD/data}"
if (( $# > 2 )) || { (( $# == 2 )) && [[ "$2" != --scheduled ]]; }; then
  echo 'Expected [--build-only|--self-hosted] [--scheduled]' >&2
  exit 2
fi
export WIKIPULSE_REQUIRE_EXPORT=1
mkdir -p -- "$WIKIPULSE_DATA_DIR"
exec 9>"$WIKIPULSE_DATA_DIR/publish.lock"
flock -n 9 || exit 75
python=pipeline/.venv/bin/python

case "${1:-}" in
  --build-only) ;;
  --self-hosted)
    : "${WIKIPULSE_RELEASE_DIR:?Set an absolute path for static releases}"
    : "${WIKIPULSE_SITE_URL:?Set the public HTTPS origin}"
    [[ "$WIKIPULSE_RELEASE_DIR" = /* ]] || exit 2
    ;;
  "")
    : "${WIKIPULSE_PAGES_PROJECT:?Set WIKIPULSE_PAGES_PROJECT to the Cloudflare Pages project}"
    : "${WIKIPULSE_SITE_URL:?Set WIKIPULSE_SITE_URL to the public HTTPS origin}"
    command -v wrangler >/dev/null
    ;;
  *) echo "Expected --build-only, --self-hosted or no argument" >&2; exit 2 ;;
esac

# Freeze the forecast before a long edition catch-up can cross midnight.
# Use the installed environment: syncing here would remove optional CPU models.
if [[ "${2:-}" == --scheduled && ! -f "$WIKIPULSE_DATA_DIR/pulse/ledger/issued-$(date -u +%F).json" ]]; then
  "$python" -m wikipulse.pulse collect
fi
key=$("$python" -m wikipulse.refresh)
marker="$WIKIPULSE_DATA_DIR/last${1:---pages}"
output=web/dist/index.html
if [[ "${1:-}" == --self-hosted ]]; then
  output="$WIKIPULSE_RELEASE_DIR/current/index.html"
fi

# A failed build or switch must remain eligible for the next check.
publish() {
  npm run build --prefix web
  npm run check:links --prefix web
  if [[ "$(date -u -d yesterday +%F)" != "${key:0:10}" ]]; then
    echo 'UTC day changed during the build. Keeping the previous release.' >&2
    return 1
  fi

  if [[ "${1:-}" == --self-hosted ]]; then
    "$python" -m wikipulse.releases publish web/dist "$WIKIPULSE_RELEASE_DIR"
  else
    "$python" -m wikipulse.releases verify web/dist
    if [[ -z "${1:-}" ]]; then
      wrangler pages deploy web/dist --project-name "$WIKIPULSE_PAGES_PROJECT" --branch main
    fi
  fi
  printf '%s\n' "$key" > "$marker.next"
  mv -f -- "$marker.next" "$marker"
}

if [[ "${2:-}" == --scheduled ]]; then
  if [[ -n "$key" ]]; then
    if [[ ! -s "$output" || ! -f "$marker" ]] || [[ "$(<"$marker")" != "$key" ]]; then
      publish "$1"
    elif [[ "$1" == --self-hosted ]] && ! "$python" -m wikipulse.releases audit "$WIKIPULSE_RELEASE_DIR"; then
      # A matching input marker is not proof the previous output is still intact.
      publish "$1"
    fi
  fi
elif [[ -n "$key" ]]; then
  publish "${1:-}"
else
  echo 'Daily ranking not yet available; retry later.' >&2
  exit 1
fi
