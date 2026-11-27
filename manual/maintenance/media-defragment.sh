#!/usr/bin/env bash
# Tighten ext4 extent layout under $MEDIA_ROOT (torrent piece writes often leave now >> best).
# Not for SSD / USB libraries: e4defrag + full copy rewrites every file (high wear, little benefit).
# Usage:
#   MEDIA_DEFRAG_ALLOW=1 media-defragment.sh path/to/file.mkv ...
#   media-defragment.sh --force path/to/file.mkv ...   # same as ALLOW=1
#   media-defragment.sh --worst [N]     # fix top N from e4defrag -c -v on MEDIA_ROOT (default 20)
#   media-defragment.sh --library       # ionice-friendly e4defrag on all of MEDIA_ROOT (long)
set -euo pipefail
SCRIPTS_ROOT="${SCRIPTS_ROOT:-/mnt/jellyfin/scripts}"
# shellcheck source=../lib/stack-paths.sh
source "${SCRIPTS_ROOT}/lib/stack-paths.sh"
# shellcheck source=../lib/lg_tv_extents.sh
source "${MANUAL_LIB_DIR:-${SCRIPTS_ROOT}/manual/lib}/lg_tv_extents.sh"

FORCE=0
if [[ "${1:-}" == "--force" ]]; then
  FORCE=1
  shift
fi
if [[ "$FORCE" -ne 1 && "${MEDIA_DEFRAG_ALLOW:-0}" != 1 ]]; then
  echo "media-defragment: disabled (SSD policy). Set MEDIA_DEFRAG_ALLOW=1 or pass --force to run." >&2
  exit 0
fi

log() { lg_tv_log -t "$*"; }

fix_path() {
  local p=$1 before now best
  [[ -f "$p" ]] || return 0
  lg_tv_is_optimizable_video "$p" || return 0
  before=$(lg_tv_file_extent_count "$p" || echo "?")
  log "defrag start: $p (extents=$before)"
  lg_tv_tighten_extents "$p"
  now=$(lg_tv_file_extent_count "$p" || echo "?")
  read -r _ best < <(lg_tv_e4defrag_now_best "$p" 2>/dev/null || echo "0 1")
  log "defrag done: $p (extents $before -> $now, best=${best:-?})"
}

fix_worst() {
  local n=${1:-20} line path
  mapfile -t paths < <(
    sudo e4defrag -c -v "$MEDIA_ROOT" 2>/dev/null \
      | awk '/^[[:space:]]*[0-9]+\. / {sub(/^[[:space:]]*[0-9]+\. /,""); print}' \
      | head -n "$n"
  )
  if [[ ${#paths[@]} -eq 0 ]]; then
    log "defrag: no fragmented files reported under $MEDIA_ROOT"
    return 0
  fi
  for path in "${paths[@]}"; do
    fix_path "$path"
  done
}

fix_library() {
  log "defrag: library pass on $MEDIA_ROOT (background ionice 3) — may take hours"
  sudo ionice -c3 nice -n19 e4defrag -v "$MEDIA_ROOT"
}

usage() {
  echo "Usage: $0 file.mkv ... | --worst [N] | --library" >&2
  exit 2
}

[[ $# -ge 1 ]] || usage
case "$1" in
  --worst)
    shift
    n=${1:-20}
  [[ "$n" =~ ^[0-9]+$ ]] || usage
    fix_worst "$n"
    ;;
  --library)
    fix_library
    ;;
  -h|--help)
    usage
    ;;
  *)
    for p in "$@"; do
      fix_path "$p"
    done
    ;;
esac