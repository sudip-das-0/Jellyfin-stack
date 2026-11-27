#!/usr/bin/env bash
# Compact LG TV optimize logs: dedupe deadletter/skipped/retries; rotate noisy stderr.
set -euo pipefail
# shellcheck source=stack-paths.sh
source "$(cd "$(dirname "$0")/../.." && pwd)/lib/stack-paths.sh"

DROP_MISSING="${1:-}"

dedupe_deadletter() {
  [[ -f "$LG_TV_DEAD" ]] || return 0
  python3 - "$LG_TV_DEAD" "$DROP_MISSING" <<'PY'
import re
import sys
from pathlib import Path

dead = Path(sys.argv[1])
drop_missing = sys.argv[2] == "--drop-missing"
pat = re.compile(r"^(?P<ts>\S+)\s+gave up after (?P<n>\d+) attempts: (?P<path>.+)$")
best: dict[str, tuple[int, str]] = {}
for line in dead.read_text(encoding="utf-8", errors="replace").splitlines():
    line = line.strip()
    if not line:
        continue
    m = pat.match(line)
    if not m:
        continue
    path = m.group("path")
    n = int(m.group("n"))
    prev = best.get(path)
    if prev is None or n >= prev[0]:
        best[path] = (n, line)

rows = sorted(best.values(), key=lambda x: x[1])
out: list[str] = []
for _n, line in rows:
    path = pat.match(line).group("path")  # type: ignore[union-attr]
    if drop_missing and not Path(path).is_file():
        continue
    out.append(line)

tmp = dead.with_suffix(".log.tmp")
tmp.write_text("\n".join(out) + ("\n" if out else ""), encoding="utf-8")
tmp.replace(dead)
print(f"deadletter: {len(rows)} unique path(s) -> {len(out)} line(s)")
PY
}

dedupe_skipped() {
  [[ -f "$LG_TV_SKIPPED" ]] || return 0
  queue_filter "$LG_TV_SKIPPED" sort -u || true
  echo "skipped: $(grep -c . "$LG_TV_SKIPPED" 2>/dev/null || echo 0) unique path(s)"
}

dedupe_retries() {
  [[ -f "$LG_TV_RETRIES" ]] || return 0
  _dedupe_retries_stream() {
    python3 - "$DROP_MISSING" <<'PY'
import sys
from pathlib import Path

drop = sys.argv[1] == "--drop-missing"
best: dict[str, int] = {}
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    parts = line.split("\t", 1)
    if len(parts) != 2:
        continue
    path, count_s = parts
    if drop and not Path(path).is_file():
        continue
    try:
        n = int(count_s)
    except ValueError:
        continue
    best[path] = max(best.get(path, 0), n)
for p in sorted(best):
    print(f"{p}\t{best[p]}")
PY
  }
  queue_filter "$LG_TV_RETRIES" _dedupe_retries_stream || true
  local n=0
  [[ -s "$LG_TV_RETRIES" ]] && n=$(grep -c . "$LG_TV_RETRIES" || true)
  echo "retries: ${n} unique path(s)"
}

rotate_if_large() {
  local file=$1 threshold=${2:-50000}
  [[ -f "$file" ]] || return 0
  local lines
  lines=$(wc -l <"$file" || echo 0)
  [[ "$lines" -gt "$threshold" ]] || return 0
  local rotated="${file}.old"
  cp -f "$file" "$rotated"
  : >"$file"
  echo "rotated ${file} (${lines} lines) -> ${rotated}"
}

mkdir -p "$(dirname "$LG_TV_DEAD")" "$(dirname "$LG_TV_LOG")"
dedupe_deadletter
dedupe_skipped
dedupe_retries
rotate_if_large "${LG_TV_DIR}/daemon.stderr.log" 100000
rotate_if_large "$LG_TV_LOG" 20000
"${LGTV_SCRIPTS}/lg-tv-normalize-queue.sh" 2>/dev/null || true