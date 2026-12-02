#!/usr/bin/env bash
# jf → jellyfin stack CLI (no args = toggle start/stop).
set -euo pipefail

dir="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
cli="${dir}/jellyfin"
if [[ ! -x "$cli" ]]; then
  cli="/mnt/jellyfin/scripts/manual/host/jellyfin-cli.sh"
fi
if [[ ! -x "$cli" ]]; then
  echo "jf: install CLI (setup-new-host.sh or copy jellyfin-cli.sh to ~/.local/bin/jellyfin)" >&2
  exit 1
fi

[[ $# -eq 0 ]] && set -- toggle
exec "$cli" "$@"