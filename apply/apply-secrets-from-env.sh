#!/usr/bin/env bash
# Apply gitignored secrets from scripts/.env to Bazarr/Jellyfin (never commit .env).
set -euo pipefail
# shellcheck source=../lib/stack-paths.sh
source "$(dirname "$0")/../lib/stack-paths.sh"

/usr/bin/python3 "${APPLY_DIR}/sync-secrets-from-env.py"
"${APPLY_DIR}/bazarr-apply-opensubtitles-apikey.sh"
"${APPLY_DIR}/apply-jellyfin-opensubtitles.sh"
/usr/bin/python3 "${APPLY_DIR}/apply-lapse-plugin.py" --settings-only || true