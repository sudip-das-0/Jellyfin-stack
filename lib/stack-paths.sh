# Shared paths (keep in sync with arr_common.py). Source from bash maintenance scripts.
JELLYFIN_MNT="${JELLYFIN_MNT:-/mnt/jellyfin}"
JELLYFIN_UUID="${JELLYFIN_UUID:-0caa73f3-4f57-4549-8e6d-fbf323866d28}"
JELLYFIN_MARKER="${JELLYFIN_MNT}/.jellyfin-external-drive"
MEDIA_ROOT="${JELLYFIN_MNT}/media"
TORRENTS_ROOT="${JELLYFIN_MNT}/torrents"
JELLYFIN_CONFIG_ROOT="${JELLYFIN_MNT}/jellyfin/config"
JELLYFIN_DB="${JELLYFIN_CONFIG_ROOT}/data/jellyfin.db"
JELLYFIN_URL="${JELLYFIN_URL:-http://127.0.0.1:8096}"
LOG_ROOT="${JELLYFIN_MNT}/logs"
STALL_LOG_DIR="${LOG_ROOT}/stall-recovery"
LG_TV_DIR="${LOG_ROOT}/lg-tv"
SCRIPTS_ROOT="${SCRIPTS_ROOT:-/mnt/jellyfin/scripts}"
# Host policy (ARR paths, LG_TV_* toggles). systemd units use the same file via EnvironmentFile=.
_STACK_ENV="${SCRIPTS_ROOT}/.env"
if [[ -f "$_STACK_ENV" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$_STACK_ENV"
  set +a
fi
unset _STACK_ENV
LIB_DIR="${SCRIPTS_ROOT}/lib"
APPLY_DIR="${SCRIPTS_ROOT}/apply"
LGTV_SCRIPTS="${SCRIPTS_ROOT}/lg-tv"
MAINT_DIR="${SCRIPTS_ROOT}/maintenance"
MANUAL_DIR="${SCRIPTS_ROOT}/manual"
MANUAL_LGTV_DIR="${MANUAL_DIR}/lg-tv"
MANUAL_LIB_DIR="${MANUAL_DIR}/lib"
MANUAL_MAINT_DIR="${MANUAL_DIR}/maintenance"
ARCHIVE_DIR="${SCRIPTS_ROOT}/archive"
HOST_DIR="${SCRIPTS_ROOT}/host"
JF_SCRIPTS="${SCRIPTS_ROOT}/jellyfin"
HOOKS_DIR="${SCRIPTS_ROOT}/hooks"
TEMP_DIR="${SCRIPTS_ROOT}/temp"
export SCRIPTS_ROOT LIB_DIR APPLY_DIR MAINT_DIR LGTV_SCRIPTS JF_SCRIPTS HOOKS_DIR HOST_DIR \
  MANUAL_DIR MANUAL_LGTV_DIR MANUAL_LIB_DIR MANUAL_MAINT_DIR ARCHIVE_DIR TEMP_DIR
# Queue/flock helpers shared with the *arr container hooks (queue_append_unique, queue_drain, ...).
# shellcheck source=../hooks/hook-lib.sh
source "${HOOKS_DIR}/hook-lib.sh"
export PYTHONPATH="${LIB_DIR}${PYTHONPATH:+:$PYTHONPATH}"
CONFIG_ROOT="${CONFIG_ROOT:-${HOME}/arr}"
SONARR_CONFIG="${CONFIG_ROOT}/config/sonarr/config.xml"
RADARR_CONFIG="${CONFIG_ROOT}/config/radarr/config.xml"
BAZARR_CONFIG="${CONFIG_ROOT}/config/bazarr/config/config.yaml"
BAZARR_DB="${CONFIG_ROOT}/config/bazarr/db/bazarr.db"
# Prefer ARR_CONFIG_ROOT from .env (docker-compose) for *arr config.xml paths.
if [[ -n "${ARR_CONFIG_ROOT:-}" ]]; then
  SONARR_CONFIG="${ARR_CONFIG_ROOT}/sonarr/config.xml"
  RADARR_CONFIG="${ARR_CONFIG_ROOT}/radarr/config.xml"
  BAZARR_CONFIG="${ARR_CONFIG_ROOT}/bazarr/config/config.yaml"
  BAZARR_DB="${ARR_CONFIG_ROOT}/bazarr/db/bazarr.db"
fi
QBIT_USER="${QBIT_USER:-Dimpu}"
QBIT_PASS="${QBIT_PASS:-adminadmin}"
SONARR_URL="${SONARR_URL:-http://127.0.0.1:8989}"
RADARR_URL="${RADARR_URL:-http://127.0.0.1:7878}"
QBIT_URL="${QBIT_URL:-http://127.0.0.1:8080}"
BAZARR_URL="${BAZARR_URL:-http://127.0.0.1:6767}"
STALL_SECONDS_DEFAULT="${STALL_SECONDS_DEFAULT:-43200}"

read_arr_api_key() {
  grep -oP '(?<=<ApiKey>)[^<]+' "${1:?}"
}

# Jellyfin API key from the DB: newest/first key, or the one named $1. Prints nothing if absent.
read_jellyfin_api_key() {
  local name=${1:-} q="SELECT AccessToken FROM ApiKeys LIMIT 1;"
  [[ -n "$name" ]] && q="SELECT AccessToken FROM ApiKeys WHERE Name='${name//\'/}' LIMIT 1;"
  sqlite3 "$JELLYFIN_DB" "$q" 2>/dev/null || true
}

read_bazarr_api_key() {
  awk '/^auth:/{a=1;next} a && /^[a-z]/ {exit} a && /^  apikey:/{print $2; exit}' "${BAZARR_CONFIG:?}"
}

read_opensubtitles_api_key_from_cfg() {
  awk '/^opensubtitlescom:/{b=1;next} b && /^[a-z]/ {exit} b && /^  api_key:/{print $2; exit}' "${BAZARR_CONFIG:?}" \
    | tr -d "'\""
}
LG_TV_QUEUE="${LG_TV_DIR}/optimize.queue"
LG_TV_LOCK="${LG_TV_DIR}/optimize.lock"
LG_TV_RETRIES="${LG_TV_DIR}/optimize.retries.tsv"
LG_TV_DEAD="${LG_TV_DIR}/optimize.deadletter.log"
LG_TV_LOG="${STALL_LOG_DIR}/lg-tv-optimize.log"
LG_TV_WATCHER_BASELINE="${LG_TV_DIR}/watcher.baseline"
LG_TV_SKIPPED="${LG_TV_DIR}/optimize.skipped"

# Master switch: 1 = remux/transcode library for LG direct-play; 0 = no queue, no encodes.
export LG_TV_OPTIMIZE_ENABLED="${LG_TV_OPTIMIZE_ENABLED:-0}"

lg_tv_optimize_enabled() {
  [[ "${LG_TV_OPTIMIZE_ENABLED}" == "1" ]]
}

# lg-tv-optimize-media.sh runs ffmpeg inside the Jellyfin container.
lg_tv_ensure_jellyfin() {
  if docker ps --format '{{.Names}}' 2>/dev/null | grep -qx jellyfin; then
    return 0
  fi
  docker start jellyfin >/dev/null 2>&1 || return 1
  sleep 2
}

# False for encode temps/backups beside masters (must never enter optimize.queue).
lg_tv_is_optimizable_video() {
  local p=${1,,}
  [[ "$p" == *".lgopt.tmp"* || "$p" == *".lgstream"* || "$p" == *".lgopt-backup"* ]] && return 1
  case "$p" in
    *.mkv|*.mp4|*.m2ts|*.ts) return 0 ;;
  esac
  return 1
}

# Library videos for LG optimize (movies/series/anime); .m2ts/.ts remux to .mkv in optimize script.
lg_tv_find_videos() {
  find "${1:?}" -type f \( -iname '*.mkv' -o -iname '*.mp4' -o -iname '*.m2ts' -o -iname '*.ts' \) \
    ! -iname '*lgopt.tmp*' ! -iname '*lgstream*' ! -iname '*.lgopt-backup'
}

# Intel QSV / VAAPI defaults for batch transcode (Jellyfin container ffmpeg).
export LG_TV_QSV_DEVICE="${LG_TV_QSV_DEVICE:-/dev/dri/renderD128}"
export LG_TV_VAAPI_DRIVER="${LG_TV_VAAPI_DRIVER:-iHD}"
export LG_TV_HW_DECODE="${LG_TV_HW_DECODE:-1}"
export LG_TV_AV1_QSV="${LG_TV_AV1_QSV:-1}"
# AV1: try HW tiers LG_TV_AV1_HW_ATTEMPTS times (re-queue on fail), then allow libx264 on next run.
export LG_TV_AV1_HW_ATTEMPTS="${LG_TV_AV1_HW_ATTEMPTS:-3}"
# Transcode cap (~15 Mbps) for H.264 output when shrinking heavy files.
export LG_TV_MAXRATE="${LG_TV_MAXRATE:-15M}"
export LG_TV_BUFSIZE="${LG_TV_BUFSIZE:-30M}"
export LG_TV_TARGET_VBITRATE_BPS="${LG_TV_TARGET_VBITRATE_BPS:-15000000}"
# Skip optimize when LG-friendly and at/below this GiB/hour rate; 0 = disable storage target.
export LG_TV_MAX_GIB_PER_HOUR="${LG_TV_MAX_GIB_PER_HOUR:-0}"
# H.264 above LG_TV_MAX_GIB_PER_HOUR uses HW transcode (not -c:v copy) when LG_TV_H264_SHRINK=1.
export LG_TV_H264_SHRINK="${LG_TV_H264_SHRINK:-1}"
# Never fall back to libx264 (CPU) unless explicitly enabled (QSV/VAAPI only by default).
export LG_TV_ALLOW_CPU_FALLBACK="${LG_TV_ALLOW_CPU_FALLBACK:-0}"
# Tolerate minor stream corruption during remux (-c:v copy).
export LG_TV_REMUX_INPUT_FLAGS="${LG_TV_REMUX_INPUT_FLAGS:--fflags +genpts+igndts -err_detect ignore_err}"
# Optional opt-out: set to 1 to leave Blu-ray REMUX / large lossless masters untouched.
export LG_TV_SKIP_REMUX="${LG_TV_SKIP_REMUX:-0}"
export LG_TV_SKIP_LOSSLESS_AUDIO="${LG_TV_SKIP_LOSSLESS_AUDIO:-0}"
export LG_TV_SKIP_LOSSLESS_MIN_BYTES="${LG_TV_SKIP_LOSSLESS_MIN_BYTES:-8589934592}"

# Timestamped LG TV optimize log line (appends to LG_TV_LOG; pass -t to also echo to stdout).
lg_tv_log() {
  local tee=0
  [[ "${1:-}" == "-t" ]] && { tee=1; shift; }
  local line
  line="$(date -Iseconds) $*"
  mkdir -p "$(dirname "$LG_TV_LOG")"
  echo "$line" >>"$LG_TV_LOG"
  (( tee )) && echo "$line"
  return 0
}

# docker compose for this stack; falls back to sudo (-n when non-interactive) without docker group.
stack_compose() {
  local -a dc=(docker compose -f "${SCRIPTS_ROOT}/docker-compose.yml")
  [[ -f "${SCRIPTS_ROOT}/.env" ]] && dc+=(--env-file "${SCRIPTS_ROOT}/.env")
  if docker info &>/dev/null; then
    (cd "$SCRIPTS_ROOT" && "${dc[@]}" "$@")
  elif [[ -t 0 ]]; then
    (cd "$SCRIPTS_ROOT" && sudo "${dc[@]}" "$@")
  else
    (cd "$SCRIPTS_ROOT" && sudo -n "${dc[@]}" "$@")
  fi
}
