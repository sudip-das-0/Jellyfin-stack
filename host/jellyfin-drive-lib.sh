#!/usr/bin/env bash
# shellcheck shell=bash
# Shared SSD mount + docker stack helpers (guard + recover).
# Sourced: must not set shell options (the guard runs without errexit on purpose).

_jellyfin_drive_lib="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../lib/stack-paths.sh
source "${_jellyfin_drive_lib}/../lib/stack-paths.sh"
unset _jellyfin_drive_lib

JELLYFIN_ENSURE_MOUNT="${HOST_DIR}/ensure-jellyfin-media-mount.sh"
# compose services when jellyfin container must stay down (RECOVER_SKIP_JELLYFIN=1)
JELLYFIN_STACK_SERVICES_NO_JF=(
  qbittorrent sonarr radarr prowlarr bazarr jellyseerr homarr glances
)
JF_STACK_PAUSE_FILE="${JF_STACK_PAUSE_FILE:-${HOME}/arr/jellyfin-drive-guard/user-paused.stack}"

jf_stack_user_paused() {
  [[ -f "$JF_STACK_PAUSE_FILE" ]]
}

jf_stack_set_paused() {
  mkdir -p "$(dirname "$JF_STACK_PAUSE_FILE")"
  date -Iseconds >"$JF_STACK_PAUSE_FILE"
}

jf_stack_clear_paused() {
  rm -f "$JF_STACK_PAUSE_FILE"
}

jellyfin_mount_ssd() {
  if mountpoint -q "$JELLYFIN_MNT" 2>/dev/null; then
    return 0
  fi
  mkdir -p "$JELLYFIN_MNT"
  if sudo -n systemctl start mnt-jellyfin.mount 2>/dev/null; then
    sleep 1
    mountpoint -q "$JELLYFIN_MNT" && return 0
  fi
  if sudo -n mount "UUID=${JELLYFIN_UUID}" "$JELLYFIN_MNT" 2>/dev/null; then
    return 0
  fi
  sudo -n mount "$JELLYFIN_MNT" 2>/dev/null
}

jellyfin_remount_ssd() {
  if mountpoint -q "$JELLYFIN_MNT" \
    && "$JELLYFIN_ENSURE_MOUNT" >/dev/null 2>&1; then
    return 0
  fi
  if sudo -n systemctl restart mnt-jellyfin.mount 2>/dev/null; then
    sleep 2
    if mountpoint -q "$JELLYFIN_MNT" \
      && "$JELLYFIN_ENSURE_MOUNT" >/dev/null 2>&1; then
      return 0
    fi
  fi
  sudo -n umount -l "$JELLYFIN_MNT" 2>/dev/null || true
  sleep 1
  jellyfin_mount_ssd || return 1
  "$JELLYFIN_ENSURE_MOUNT"
}

# Mount if needed, remount when host or qBit bind is stale; ends with ensure-jellyfin-media-mount.
jellyfin_prepare_volume() {
  if ! mountpoint -q "$JELLYFIN_MNT" 2>/dev/null; then
    jellyfin_mount_ssd || return 1
  elif ! test -r "$TORRENTS_ROOT"; then
    jellyfin_remount_ssd || return 1
  elif jellyfin_container_running qbittorrent \
    && ! docker exec qbittorrent test -r /data/torrents 2>/dev/null; then
    jellyfin_remount_ssd || return 1
  elif ! "$JELLYFIN_ENSURE_MOUNT" >/dev/null 2>&1; then
    jellyfin_remount_ssd || return 1
  fi
  "$JELLYFIN_ENSURE_MOUNT"
}

jellyfin_stack_running() {
  mountpoint -q "$JELLYFIN_MNT" 2>/dev/null || return 1
  stack_compose ps --status running -q 2>/dev/null | grep -q .
}

jellyfin_stack_up() {
  local skip_jf="${RECOVER_SKIP_JELLYFIN:-0}"
  jellyfin_prepare_volume || return 1
  if [[ "$skip_jf" == "1" ]]; then
    stack_compose up -d "${JELLYFIN_STACK_SERVICES_NO_JF[@]}"
  else
    stack_compose up -d
  fi
}

jellyfin_stack_down() {
  local logger=${1:-}
  mountpoint -q "$JELLYFIN_MNT" 2>/dev/null || return 0
  if ! jellyfin_stack_running; then
    return 0
  fi
  stack_compose stop
  [[ -n "$logger" ]] && "$logger" "compose stop (full stack)"
}

# Names of running containers, one per line (single docker call; empty if docker is down).
jellyfin_running_containers() {
  docker ps --format '{{.Names}}' 2>/dev/null || true
}

# jellyfin_container_running NAME [RUNNING_LIST]: pass a cached list to avoid extra docker calls.
jellyfin_container_running() {
  local name=$1 list=${2-}
  [[ -n "$list" ]] || list=$(jellyfin_running_containers)
  grep -qx -- "$name" <<<"$list"
}

jellyfin_qbit_pause_all() {
  command -v python3 >/dev/null 2>&1 || return 0
  [[ -r "${LIB_DIR}/arr_common.py" ]] || return 0
  jellyfin_container_running qbittorrent || return 0
  python3 - <<PY || true
import sys
sys.path.insert(0, "${LIB_DIR}")
from arr_common import qbit_pause_all
qbit_pause_all()
PY
}
