#!/usr/bin/env bash
# Ensure Portainer login matches PORTAINER_* in scripts/.env.
# Run after a fresh Portainer data dir if the UI still shows the first-time wizard.
set -euo pipefail
# shellcheck source=../lib/stack-paths.sh
source "$(dirname "$0")/../lib/stack-paths.sh"

PORT_URL="${PORTAINER_URL:-http://127.0.0.1:9000}"
USER="${PORTAINER_ADMIN_USER:?Set PORTAINER_ADMIN_USER in scripts/.env}"
PASS="${PORTAINER_ADMIN_PASSWORD:?Set PORTAINER_ADMIN_PASSWORD in scripts/.env}"
# Default min length to len(password) so Portainer does not force-change weak LAN passwords.
# Override with PORTAINER_REQUIRED_PASSWORD_LENGTH in .env (1 = effectively no length policy).
REQ_PW_LEN="${PORTAINER_REQUIRED_PASSWORD_LENGTH:-${#PASS}}"
((REQ_PW_LEN < 1)) && REQ_PW_LEN=1
BCrypt_FILE="${ARR_CONFIG_ROOT:-$HOME/arr/config}/portainer/admin-bcrypt"

mkdir -p "$(dirname "$BCrypt_FILE")"
printf '%s' "$PASS" >"$BCrypt_FILE"
chmod 600 "$BCrypt_FILE"

jwt_for() {
  local u=$1 p=$2
  curl -sS -X POST "$PORT_URL/api/auth" -H 'Content-Type: application/json' \
    -d "$(python3 -c "import json; print(json.dumps({'username':'$u','password':'$p'}))")" \
    | python3 -c "import sys,json; print(json.load(sys.stdin).get('jwt',''))"
}

JWT=$(jwt_for "$USER" "$PASS" || true)
[[ -z "$JWT" ]] && JWT=$(jwt_for admin "$PASS" || true)
if [[ -z "$JWT" ]]; then
  echo "Portainer auth failed at $PORT_URL (is the container up? was admin created?)" >&2
  exit 1
fi

curl -sf -X PUT "$PORT_URL/api/settings" \
  -H "Authorization: Bearer $JWT" -H 'Content-Type: application/json' \
  -d "$(REQ_PW_LEN="$REQ_PW_LEN" python3 -c "import json,os; print(json.dumps({'InternalAuthSettings':{'RequiredPasswordLength':int(os.environ['REQ_PW_LEN'])}}))")" >/dev/null

USER_ID=$(curl -sf -H "Authorization: Bearer $JWT" "$PORT_URL/api/users/me" | python3 -c "import sys,json; print(json.load(sys.stdin)['Id'])")
curl -sf -X PUT "$PORT_URL/api/users/$USER_ID" \
  -H "Authorization: Bearer $JWT" -H 'Content-Type: application/json' \
  -d "$(python3 -c "import json; print(json.dumps({'username':'$USER','role':1,'forceChangePassword':False}))")" >/dev/null

JWT2=$(jwt_for "$USER" "$PASS" || true)
[[ -n "$JWT2" ]] || { echo "Login as $USER failed after rename" >&2; exit 1; }
echo "Portainer login: $USER (HTTP $PORT_URL)"