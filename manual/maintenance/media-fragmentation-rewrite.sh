#!/usr/bin/env bash
# Find ext4 files where current extents exceed the theoretical minimum (now > best),
# then fix stubborn cases by copying the file on the same filesystem and replacing in place.
#
# Usage:
#   media-fragmentation-rewrite.sh [OPTS] [PATH ...]     # analyze (default)
#   media-fragmentation-rewrite.sh --fix [OPTS] [PATH ...] # defrag, then in-place rewrite if still bad
#
# PATH may be files or directories. With no paths, scans $MEDIA_ROOT.
#
# Options:
#   --fix              Apply e4defrag, then contiguous rewrite when now stays > best
#   --force            Skip SSD guard (same as MEDIA_FRAG_REWRITE_ALLOW=1)
#   --videos-only      Only video extensions (see lg_tv_is_optimizable_video)
#   --min-gap N        Only report/fix when now - best >= N (default: 1)
#   --limit N          Cap number of files to fix (default: unlimited)
#   -q                 Quiet analyze (counts only unless fragmented lines exist)
#
# Requires: ext4, e4defrag, root for defrag/rewrite on mounted library.
set -euo pipefail

SCRIPTS_ROOT="${SCRIPTS_ROOT:-/mnt/jellyfin/scripts}"
# shellcheck source=../../lib/stack-paths.sh
source "${SCRIPTS_ROOT}/lib/stack-paths.sh"
# shellcheck source=../lib/lg_tv_extents.sh
source "${MANUAL_LIB_DIR}/lg_tv_extents.sh"

FRAG_LOG="${LOG_ROOT}/fragmentation-rewrite.log"

log() {
  local tee=0
  [[ "${1:-}" == "-t" ]] && { tee=1; shift; }
  local line
  line="$(date -Iseconds) $*"
  mkdir -p "$(dirname "$FRAG_LOG")"
  echo "$line" >>"$FRAG_LOG"
  (( tee )) && echo "$line"
}

usage() {
  sed -n '3,18p' "$0" | sed 's/^# \{0,1\}//'
  exit 2
}

FORCE=0
FIX=0
VIDEOS_ONLY=0
MIN_GAP=1
LIMIT=0
QUIET=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --fix) FIX=1; shift ;;
    --force) FORCE=1; shift ;;
    --videos-only) VIDEOS_ONLY=1; shift ;;
    --min-gap)
      MIN_GAP=${2:?}
      shift 2
      ;;
    --limit)
      LIMIT=${2:?}
      shift 2
      ;;
    -q) QUIET=1; shift ;;
    -h|--help) usage ;;
    --) shift; break ;;
    -*) echo "Unknown option: $1" >&2; usage ;;
    *) break ;;
  esac
done

if [[ "$FORCE" -ne 1 && "${MEDIA_FRAG_REWRITE_ALLOW:-0}" != 1 ]]; then
  echo "media-fragmentation-rewrite: disabled (SSD policy). Set MEDIA_FRAG_REWRITE_ALLOW=1 or --force." >&2
  exit 0
fi

if [[ $# -eq 0 ]]; then
  set -- "$MEDIA_ROOT"
fi

strip_ansi() { sed 's/\x1b\[[0-9;?]*[a-zA-Z]//g'; }

e4defrag_usable() {
  command -v e4defrag >/dev/null
}

# Prints: path<TAB>now<TAB>best  (best fixed at 1; good enough for torrent piece gaps)
filefrag_scan_dir() {
  local root=${1:?} f n
  while IFS= read -r -d '' f; do
    [[ -f "$f" ]] || continue
    want_video "$f" || continue
    n=$(lg_tv_file_extent_count "$f" 2>/dev/null) || continue
    [[ "$n" =~ ^[0-9]+$ ]] || continue
    if (( n > 1 && (n - 1) >= MIN_GAP )); then
      printf '%s\t%s\t%s\n' "$f" "$n" "1"
    fi
  done < <(find "$root" -type f ! -name '.*' -print0 2>/dev/null)
}

# Prints: path<TAB>now<TAB>best
e4defrag_scan_dir() {
  local root=${1:?}
  [[ -e "$root" ]] || return 0
  local out rc=0
  if e4defrag_usable; then
    if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
      out=$(sudo e4defrag -c -v "$root" 2>/dev/null) || rc=$?
    else
      out=$(e4defrag -c -v "$root" 2>/dev/null) || rc=$?
    fi
  else
    rc=1
  fi
  if (( rc != 0 )) || [[ -z "$out" ]]; then
    log -t "e4defrag scan unavailable for $root — using filefrag (run with sudo for now/best detail)"
    filefrag_scan_dir "$root"
    return 0
  fi
  printf '%s\n' "$out" | strip_ansi | awk -v mg="$MIN_GAP" '
/^\[[0-9]+\/[0-9]+\].*\// {
  line=$0
  while (match(line, /\[[0-9]+\/[0-9]+\]/)) line=substr(line,RSTART+RLENGTH)
  if (line ~ /^\//) last_path=line
}
/^[ \t]+[0-9]+\/[0-9]+/ {
  if (match($0, /[0-9]+\/[0-9]+/)) {
    split(substr($0,RSTART,RLENGTH), a, "/")
    if (last_path != "" && a[1]+0 > a[2]+0 && (a[1]+0 - a[2]+0) >= mg+0)
      printf "%s\t%s\t%s\n", last_path, a[1], a[2]
    last_path=""
  }
}'
}

# Prints: path<TAB>now<TAB>best
e4defrag_scan_file() {
  local f=${1:?}
  [[ -f "$f" ]] || return 0
  local now best n
  if e4defrag_usable && read -r now best < <(lg_tv_e4defrag_now_best "$f" 2>/dev/null); then
    [[ "$now" =~ ^[0-9]+$ && "$best" =~ ^[0-9]+$ ]] || return 0
    (( now > best && (now - best) >= MIN_GAP )) || return 0
    printf '%s\t%s\t%s\n' "$f" "$now" "$best"
    return 0
  fi
  n=$(lg_tv_file_extent_count "$f" 2>/dev/null) || return 0
  [[ "$n" =~ ^[0-9]+$ ]] || return 0
  (( n > 1 && (n - 1) >= MIN_GAP )) || return 0
  printf '%s\t%s\t%s\n' "$f" "$n" "1"
}

scan_paths() {
  local p
  for p in "$@"; do
    if [[ -d "$p" ]]; then
      e4defrag_scan_dir "$p"
    elif [[ -f "$p" ]]; then
      e4defrag_scan_file "$p"
    else
      log -t "skip (missing): $p"
    fi
  done
}

want_video() {
  local p=$1
  (( VIDEOS_ONLY )) || return 0
  lg_tv_is_optimizable_video "$p"
}

# One row per path; fix pass processes highest extent count first (do not sort -u on column 2 only).
queue_fragmented() {
  sort -u -t $'\t' -k1,1 | sort -t $'\t' -k2,2nr
}

file_extent_snapshot() {
  local f=$1 now best
  if e4defrag_usable && read -r now best < <(lg_tv_e4defrag_now_best "$f" 2>/dev/null); then
    [[ "$now" =~ ^[0-9]+$ && "$best" =~ ^[0-9]+$ ]] || true
  fi
  [[ "$now" =~ ^[0-9]+$ ]] || now=$(lg_tv_file_extent_count "$f" 2>/dev/null || echo 0)
  [[ "$best" =~ ^[0-9]+$ && "$best" -gt 0 ]] || best=1
  printf '%s %s\n' "$now" "$best"
}

rewrite_if_still_fragmented() {
  local f=$1 before now best after
  read -r before best < <(file_extent_snapshot "$f")

  if e4defrag_usable; then
    lg_tv_defrag_file "$f" || true
    read -r now best < <(file_extent_snapshot "$f")
    if [[ "$now" -le "$best" ]]; then
      log -t "defrag ok: $f (extents ${before}->${now}, best=$best)"
      return 0
    fi
    log -t "defrag insufficient: $f (extents=$now best=$best) — contiguous rewrite"
  else
    now=$before
    log -t "rewrite (no e4defrag): $f (extents=$now best=$best)"
  fi

  read -r _ after _ < <(lg_tv_contiguous_rewrite "$f" 2>/dev/null || echo "0 0 $f")
  e4defrag_usable && lg_tv_defrag_file "$f" || true
  read -r now best < <(file_extent_snapshot "$f")

  if [[ "$now" -le "$best" ]]; then
    log -t "rewrite ok: $f (extents ${before}->${now}, best=$best)"
    return 0
  fi
  log -t "rewrite still fragmented: $f (extents=$now best=$best)"
  return 1
}

main_analyze() {
  local path now best n=0
  while IFS=$'\t' read -r path now best; do
    [[ -n "$path" ]] || continue
    want_video "$path" || continue
    n=$((n + 1))
    if (( !QUIET )); then
      printf 'FRAGMENTED\t%s\textents=%s\tbest=%s\tgap=%s\n' "$path" "$now" "$best" $((now - best))
    fi
  done < <(scan_paths "$@" | sort -u -t $'\t' -k1,1)

  if (( QUIET )); then
    echo "fragmented_files=$n"
  elif (( n == 0 )); then
    echo "No files with now > best (min-gap=$MIN_GAP) under: $*"
  fi
  return 0
}

main_fix() {
  local fixed=0 failed=0 n=0
  local path now best
  while IFS=$'\t' read -r path now best; do
    [[ -n "$path" ]] || continue
    want_video "$path" || continue
    (( LIMIT == 0 || n < LIMIT )) || break
    n=$((n + 1))
    if rewrite_if_still_fragmented "$path"; then
      fixed=$((fixed + 1))
    else
      failed=$((failed + 1))
    fi
  done < <(scan_paths "$@" | queue_fragmented)

  log -t "fragmentation fix done: fixed=$fixed failed=$failed scanned_for_fix=$n"
  echo "fixed=$fixed failed=$failed"
  (( failed == 0 ))
}

if (( FIX )); then
  main_fix "$@"
else
  main_analyze "$@"
fi