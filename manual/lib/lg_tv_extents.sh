# ext4 extent helpers (filefrag / e4defrag). Source from stack-paths.sh or maintenance scripts.
# LG optimize does not call these unless LG_TV_TIGHTEN_EXTENTS=1 (off by default on SSD).
lg_tv_file_extent_count() {
  local p=${1:?}
  [[ -f "$p" ]] || return 1
  filefrag -v "$p" 2>/dev/null | awk -F: '/extents found/{
    sub(/^[^:]*:[ \t]*/,""); if (match($0,/^[0-9]+/)) print substr($0,RSTART,RLENGTH); exit
  }'
}

# Prints: <current_extents> <best_extents> (e4defrag -c -v Total/best line).
lg_tv_e4defrag_now_best() {
  local p=${1:?}
  [[ -f "$p" ]] || return 1
  local out
  if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
    out=$(sudo e4defrag -c -v "$p" 2>/dev/null) || return 1
  else
    out=$(e4defrag -c -v "$p" 2>/dev/null) || return 1
  fi
  awk '/Total\/best/{split($NF,a,"/"); print a[1], a[2]; exit}' <<<"$out"
}

# Full read/write on the same filesystem for a tighter layout than in-place piece writes.
lg_tv_contiguous_rewrite() {
  local src=${1:?} dir base tmp old
  [[ -f "$src" ]] || return 1
  dir=$(dirname "$src")
  base=$(basename "$src")
  tmp="$dir/.${base}.contig.$$"
  old="$dir/.${base}.contig-old.$$"
  local before after sz sz2
  before=$(lg_tv_file_extent_count "$src" || echo 0)

  ionice -c3 nice -n10 cp --reflink=never --sparse=never "$src" "$tmp" || {
    rm -f "$tmp"
    return 1
  }
  sync
  sz=$(stat -c%s "$src" 2>/dev/null || echo 0)
  sz2=$(stat -c%s "$tmp" 2>/dev/null || echo 0)
  if [[ "$sz" != "$sz2" || "$sz" -eq 0 ]]; then
    rm -f "$tmp"
    return 1
  fi
  mv -f "$src" "$old"
  mv -f "$tmp" "$src"
  after=$(lg_tv_file_extent_count "$src" || echo 0)
  if [[ "$before" =~ ^[0-9]+$ && "$after" =~ ^[0-9]+$ && "$after" -gt "$before" ]]; then
    mv -f "$src" "$tmp"
    mv -f "$old" "$src"
    rm -f "$tmp"
    return 1
  fi
  rm -f "$old"
  printf '%s %s %s\n' "$before" "$after" "$src"
}

lg_tv_defrag_file() {
  local p=${1:?}
  [[ -f "$p" ]] || return 1
  if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
    sudo ionice -c3 nice -n19 e4defrag "$p" >/dev/null 2>&1 || return 1
  else
    ionice -c3 nice -n19 e4defrag "$p" >/dev/null 2>&1 || return 1
  fi
}

# Reduce extents when e4defrag cannot reach the theoretical minimum (e.g. torrent piece layout).
lg_tv_tighten_extents() {
  local p=${1:?} now best
  read -r now best < <(lg_tv_e4defrag_now_best "$p" 2>/dev/null || true)
  if [[ ! "$now" =~ ^[0-9]+$ || "$now" -eq 0 ]]; then
    now=$(lg_tv_file_extent_count "$p" || echo 0)
  fi
  if [[ ! "$best" =~ ^[0-9]+$ || "$best" -eq 0 ]]; then
    best=1
  fi
  if [[ "$now" -le "$best" ]]; then
    return 0
  fi
  lg_tv_defrag_file "$p" || true
  read -r now best < <(lg_tv_e4defrag_now_best "$p" 2>/dev/null || true)
  if [[ ! "$now" =~ ^[0-9]+$ || "$now" -eq 0 ]]; then
    now=$(lg_tv_file_extent_count "$p" || echo 0)
  fi
  if [[ "$now" -gt "$best" ]]; then
    lg_tv_contiguous_rewrite "$p" >/dev/null || true
    lg_tv_defrag_file "$p" || true
  fi
}