#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
umask 077
config=$HOME/.config/wikipulse
units=$HOME/.config/systemd/user
jobs=(daily history backup benchmark monitor)
timers=("${jobs[@]/#/wikipulse-local@}")
timers=("${timers[@]/%/.timer}")
case "${1:-status}" in
  status)
    systemctl --user list-timers "${timers[@]}"
    export WIKIPULSE_RELEASE_DIR="$HOME/.local/share/wikipulse/releases"
    export WIKIPULSE_HEAVY_CHALLENGERS=true
    exec pipeline/.venv/bin/python -m wikipulse.automation health ;;
  stop)
    systemctl --user disable --now "${timers[@]}"
    exit 0 ;;
  start) ;;
  *) echo 'Usage: scripts/local-automation.sh [start|status|stop]' >&2; exit 2 ;;
esac
for command in npm gpg flock systemctl; do command -v "$command" >/dev/null; done
[[ -x pipeline/.venv/bin/python && -x web/node_modules/.bin/vite ]] || { echo 'Install locked pipeline and web dependencies first.' >&2; exit 1; }
mkdir -p "$config" "$units"
link() {
  if [[ ! -e "$2" && ! -L "$2" ]]; then ln -s -- "$1" "$2"; fi
  [[ "$1" -ef "$2" ]] || { echo "Refusing to replace $2" >&2; exit 1; }
}
link "$PWD" "$config/project"
for file in wikipulse-local@.{service,timer}; do link "$PWD/scripts/$file" "$units/$file"; done
export WIKIPULSE_BACKUP_SECRET="$config/recovery.key"
if [[ ! -e "$WIKIPULSE_BACKUP_SECRET" ]]; then
  pipeline/.venv/bin/python -m wikipulse.automation init-key
fi
systemctl --user daemon-reload
systemctl --user enable --now "${timers[@]}"
if [[ "$units/wikipulse-collect.timer" -ef scripts/wikipulse-collect.timer ]] && systemctl --user is-enabled --quiet wikipulse-collect.timer; then
  systemctl --user disable --now wikipulse-collect.timer
fi
systemctl --user start --no-block wikipulse-local@daily.service
systemctl --user list-timers "${timers[@]}"
