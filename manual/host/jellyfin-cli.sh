#!/usr/bin/env bash
# jf / jellyfin — toggle or control the *arr + Jellyfin compose stack.
set -euo pipefail

source_stack_paths() {
  local p script_dir
  script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  for p in "${SCRIPTS_ROOT:-/mnt/jellyfin/scripts}/lib/stack-paths.sh" \
           "${script_dir}/../../lib/stack-paths.sh"; do
    if [[ -f "$p" ]]; then
      # shellcheck source=/dev/null
      source "$p"
      return 0
    fi
  done
  echo "jf: stack-paths.sh not found (mount jellyfin SSD?)" >&2
  exit 1
}

source_stack_paths
# shellcheck source=../../host/jellyfin-drive-lib.sh
source "${HOST_DIR}/jellyfin-drive-lib.sh"

cmd="${1:-toggle}"
shift || true

require_mount() {
  mountpoint -q "$JELLYFIN_MNT" 2>/dev/null || {
    echo "jf: $JELLYFIN_MNT not mounted" >&2
    exit 1
  }
}

stack_is_running() {
  require_mount
  stack_compose ps --status running -q 2>/dev/null | grep -q .
}

cmd_up() {
  jf_stack_clear_paused
  jellyfin_prepare_volume || exit 1
  if stack_is_running; then
    echo "jf: up"
    stack_compose ps
    return 0
  fi
  echo "jf: up"
  stack_compose up -d
  stack_compose ps
}

cmd_down() {
  require_mount
  jf_stack_set_paused
  if ! stack_is_running; then
    echo "jf: down"
    return 0
  fi
  echo "jf: down"
  stack_compose stop
}

cmd_toggle() {
  if stack_is_running; then
    cmd_down
  else
    cmd_up
  fi
}

usage() {
  cat <<'EOF'
Usage: jf [command]

  (no command)       toggle up ↔ down
  start, up          compose up -d
  stop, down         compose stop
  toggle             same as bare jf
  status             compose ps
  restart [svc]      compose restart
  logs [svc|all]     follow logs
  pull [svc]         compose pull
EOF
}

case "$cmd" in
  start|up) cmd_up ;;
  stop|down) cmd_down ;;
  toggle|"") cmd_toggle ;;
  status|ps) require_mount; stack_compose ps ;;
  restart) require_mount; stack_compose restart "$@" ;;
  logs)
    require_mount
    [[ "${1:-}" == "all" ]] && stack_compose logs -f || stack_compose logs -f "${1:-jellyfin}"
    ;;
  pull) require_mount; stack_compose pull "$@" ;;
  help|-h|--help) usage ;;
  *)
    echo "jf: unknown command: $cmd (jf help)" >&2
    exit 1
    ;;
esac