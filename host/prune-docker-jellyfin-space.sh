#!/usr/bin/env bash
# Docker + Jellyfin cache hygiene (safe for the media stack). Idempotent.
# Usage: prune-docker-jellyfin-space.sh [--dry-run]
set -euo pipefail
# shellcheck source=../lib/stack-paths.sh
source "$(dirname "$0")/../lib/stack-paths.sh"

DRY=0
[[ "${1:-}" == "--dry-run" ]] && DRY=1

JFIN_CACHE="${JELLYFIN_MNT}/jellyfin/cache"
LGOPT="${JFIN_CACHE}/lgopt"
PROWLARR_LOGS="${ARR_CONFIG_ROOT:-$HOME/arr/config}/prowlarr/logs"

reclaimed=0

run() {
  if [[ "$DRY" -eq 1 ]]; then
    echo "dry-run: $*"
  else
    "$@"
  fi
}

rm_file() {
  local f="$1"
  [[ -f "$f" ]] || return 0
  if fuser -s "$f" 2>/dev/null; then
    echo "skip in-use: $f"
    return 0
  fi
  local bytes
  bytes=$(stat -c %s "$f" 2>/dev/null || echo 0)
  if [[ "$DRY" -eq 1 ]]; then
    echo "would remove $(numfmt --to=iec-i --suffix=B "$bytes" 2>/dev/null || echo "${bytes}B") $f"
  else
    rm -f -- "$f"
    echo "removed $(numfmt --to=iec-i --suffix=B "$bytes" 2>/dev/null || echo "${bytes}B") $f"
  fi
  reclaimed=$((reclaimed + bytes))
}

echo "=== Docker: stopped containers + dangling layers ==="
if [[ "$DRY" -eq 1 ]]; then
  docker ps -a -f status=exited --format '{{.Names}}' | sed 's/^/would prune container: /' || true
  docker image ls -f dangling=true -q | sed 's/^/would prune dangling image: /' || true
else
  docker container prune -f
  docker image prune -f
fi

echo "=== Docker: images with no container (leftover pulls) ==="
while IFS= read -r line; do
  [[ -z "$line" ]] && continue
  img=$(echo "$line" | awk '{print $1}')
  id=$(echo "$line" | awk '{print $3}')
  cnt=$(docker ps -a --filter "ancestor=$img" -q 2>/dev/null | wc -l)
  [[ "$cnt" -eq 0 ]] || continue
  if [[ "$DRY" -eq 1 ]]; then
    echo "would remove unused image: $line"
  else
    docker image rm "$id" 2>/dev/null && echo "removed unused image: $img" || true
  fi
done < <(docker images --format '{{.Repository}}:{{.Tag}} {{.Size}} {{.ID}}' 2>/dev/null || true)

echo "=== Jellyfin LG optimize cache (stale temps + benchmarks) ==="
if [[ -d "$LGOPT" ]]; then
  shopt -s nullglob
  for f in "$LGOPT"/*.lgopt.tmp.mkv "$LGOPT"/bench-*.mkv; do
    rm_file "$f"
  done
  shopt -u nullglob
else
  echo "no $LGOPT"
fi

echo "=== Prowlarr logs (keep newest 7 numbered) ==="
if [[ -d "$PROWLARR_LOGS" ]]; then
  mapfile -t old < <(ls -1 "$PROWLARR_LOGS"/prowlarr.[0-9]*.txt 2>/dev/null | sort -t. -k2 -nr | tail -n +8 || true)
  for f in "${old[@]}"; do
    [[ -f "$f" ]] || continue
    if [[ "$DRY" -eq 1 ]]; then
      echo "would remove prowlarr log: $f"
    else
      rm -f -- "$f"
      echo "removed prowlarr log: $f"
    fi
  done
  [[ "${#old[@]}" -eq 0 ]] && echo "prowlarr logs already trimmed"
else
  echo "no $PROWLARR_LOGS"
fi

echo "=== Stack log rotation (prune-stall-logs.py) ==="
if [[ "$DRY" -eq 1 ]]; then
  echo "would run prune-stall-logs.py"
else
  /usr/bin/python3 "${MAINT_DIR}/prune-stall-logs.py" || true
fi

if [[ "$DRY" -eq 0 ]] && [[ "$reclaimed" -gt 0 ]]; then
  echo "reclaimed ~$(numfmt --to=iec-i --suffix=B "$reclaimed" 2>/dev/null || echo "${reclaimed} bytes") from Jellyfin cache files"
fi
docker system df