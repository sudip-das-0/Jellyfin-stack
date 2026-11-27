#!/usr/bin/env bash
# Purpose: Inject OpenSubtitles API key into Bazarr container after start.
# Runs: register-stack-hooks.sh
set -euo pipefail
# shellcheck source=stack-paths.sh
source "$(dirname "$0")/../lib/stack-paths.sh"

CFG="$BAZARR_CONFIG"
KEY="${OPENSUBTITLES_API_KEY:-}"
if [[ -z "$KEY" ]]; then
  KEY=$(read_opensubtitles_api_key_from_cfg 2>/dev/null || true)
fi
if [[ -z "$KEY" ]]; then
  KEY=$(docker exec bazarr sed -n "/'api_key': '/p" /app/bazarr/bin/bazarr/app/get_providers.py 2>/dev/null | head -1 | sed "s/.*'api_key': '\\([^']*\\)'.*/\\1/")
fi
[[ -n "$KEY" ]] || { echo "No OPENSUBTITLES_API_KEY in .env or opensubtitlescom.api_key in $CFG" >&2; exit 1; }

TARGET=/app/bazarr/bin/bazarr/app/get_providers.py
for _ in $(seq 1 30); do
  docker exec bazarr test -f "$TARGET" 2>/dev/null && break
  sleep 2
done

docker exec bazarr sed -i "s/'api_key': '[^']*'/'api_key': '${KEY}'/" "$TARGET"
echo "OpenSubtitles API key applied in Bazarr container."
