#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=../lib/stack-paths.sh
source "$(dirname "$0")/../lib/stack-paths.sh"

QUEUE="${STALL_LOG_DIR}/lapse-sync-after-sub.queue"
[[ -s "$QUEUE" ]] || exit 0

mapfile -t paths < <(queue_drain "$QUEUE" | sort -u)
[[ ${#paths[@]} -gt 0 ]] || exit 0

export PYTHONPATH="${LIB_DIR}${PYTHONPATH:+:$PYTHONPATH}"
if ! /usr/bin/python3 "${MAINT_DIR}/process-lapse-sync-queue.py" "${paths[@]}"; then
  queue_append "$QUEUE" "${paths[@]}"
  exit 1
fi