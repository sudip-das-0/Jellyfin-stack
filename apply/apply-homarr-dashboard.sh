#!/usr/bin/env bash
# Apps, integrations, Docker CPU/RAM + stack widgets on the default Homarr board.
set -euo pipefail
# shellcheck source=../lib/stack-paths.sh
source "$(dirname "$0")/../lib/stack-paths.sh"

: "${HOMARR_ADMIN_USER:?Set HOMARR_ADMIN_USER in scripts/.env}"
: "${HOMARR_ADMIN_PASSWORD:?Set HOMARR_ADMIN_PASSWORD in scripts/.env}"

exec /usr/bin/python3 "$(dirname "$0")/apply-homarr-dashboard.py"