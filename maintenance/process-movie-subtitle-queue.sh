#!/usr/bin/env bash
# Drain Radarr import queue: YIFY / subliminal sidecars for movies still missing English subs.
set -euo pipefail
# shellcheck source=../lib/stack-paths.sh
source "$(dirname "$0")/../lib/stack-paths.sh"

QUEUE="${STALL_LOG_DIR}/movie-subtitle-download.queue"
[[ -s "$QUEUE" ]] || exit 0

mapfile -t paths < <(queue_drain "$QUEUE" | sort -u)
[[ ${#paths[@]} -gt 0 ]] || exit 0

host_paths=()
for p in "${paths[@]}"; do
  [[ -z "$p" ]] && continue
  if [[ "$p" == /data/media/* ]]; then
    p="${JELLYFIN_MNT}/${p#/data/}"
  fi
  [[ -f "$p" ]] || continue
  host_paths+=("$p")
done
[[ ${#host_paths[@]} -gt 0 ]] || exit 0

if ! /usr/bin/python3 "${MAINT_DIR}/download-movie-subs-yify.py" "${host_paths[@]}"; then
  queue_append "$QUEUE" "${paths[@]}"
  exit 1
fi