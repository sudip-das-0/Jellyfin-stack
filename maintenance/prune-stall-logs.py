#!/usr/bin/env python3
"""Trim/rotate maintenance and LG optimize logs under /mnt/jellyfin/logs."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from arr_common import (
    JELLYFIN_CONFIG_ROOT,
    LG_TV_DIR,
    LOG_ROOT,
    STALL_LOG_DIR,
    append_recovery_log,
    prune_dated_logs,
    rotate_log_file,
    trim_log_tail,
)

LG_LOG = STALL_LOG_DIR / "lg-tv-optimize.log"
QBIT_LOG = STALL_LOG_DIR / "qbit-missing-cleanup.log"
_LG_NOISE = (
    "gave up after",
    "re-queued (attempt",
    "vaapi hevc path failed",
    "encode tier failed",
    "encode tier timed out",
    "all encode tiers failed",
    "optimize produced no output",
)
_LG_DONE = (
    "done:",
    "skip (already LG-friendly):",
    "skip (already LG-friendly, untagged audio):",
)


def _unlink_paths(paths: list[Path]) -> int:
    removed = 0
    for p in paths:
        if p.is_file():
            p.unlink(missing_ok=True)
            removed += 1
    return removed


def prune_numbered_service_logs(directory: Path, pattern: re.Pattern[str], *, keep: int = 7) -> int:
    """Drop old Sonarr/Radarr ``name.NNN.txt`` rotations (keep newest *keep* by index)."""
    if not directory.is_dir():
        return 0
    buckets: dict[str, list[tuple[int, Path]]] = {}
    for entry in directory.iterdir():
        if not entry.is_file():
            continue
        m = pattern.match(entry.name)
        if not m:
            continue
        key, idx = m.group(1), int(m.group(2))
        buckets.setdefault(key, []).append((idx, entry))
    drop: list[Path] = []
    for files in buckets.values():
        files.sort(key=lambda x: x[0])
        drop.extend(p for _, p in files[: max(0, len(files) - keep)])
    return _unlink_paths(drop)


def prune_qbit_rotations(*, keep: int = 12) -> int:
    qdir = LOG_ROOT / "qbittorrent"
    if not qdir.is_dir():
        return 0
    # Active log + .bak chain; numbered .bakN are historical.
    baks = sorted(
        (p for p in qdir.iterdir() if p.is_file() and re.match(r"^qbittorrent\.log\.bak\d*$", p.name)),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return _unlink_paths(baks[keep:])


def prune_lg_tv_log_artifacts() -> int:
    drop: list[Path] = []
    for name in ("daemon.stderr.log.old",):
        p = LG_TV_DIR / name
        if p.is_file() and p.stat().st_size > 0:
            drop.append(p)
    for entry in LG_TV_DIR.glob("*-2026*.log"):
        if entry.is_file():
            drop.append(entry)
    stale = STALL_LOG_DIR / "lg-tv-optimize.log.old"
    if stale.is_file():
        drop.append(stale)
    return _unlink_paths(drop)


def prune_jellyfin_server_logs(*, keep_days: int = 10) -> int:
    log_dir = JELLYFIN_CONFIG_ROOT / "log"
    if not log_dir.is_dir():
        return 0
    removed = 0
    from datetime import datetime, timedelta

    cutoff = datetime.now().date() - timedelta(days=keep_days)
    jf_pat = re.compile(r"^log_(\d{8})\.log$")
    for entry in log_dir.iterdir():
        if not entry.is_file():
            continue
        m = jf_pat.match(entry.name)
        if not m:
            continue
        try:
            day = datetime.strptime(m.group(1), "%Y%m%d").date()
        except ValueError:
            continue
        if day < cutoff:
            entry.unlink(missing_ok=True)
            removed += 1
    cutoff_ts = __import__("time").time() - keep_days * 86400
    for entry in log_dir.glob("FFmpeg.Transcode-*.log"):
        if entry.is_file() and entry.stat().st_mtime < cutoff_ts:
            entry.unlink(missing_ok=True)
            removed += 1
    return removed


def scrub_lg_resolved_log() -> int:
    if not LG_LOG.is_file():
        return 0
    lines = LG_LOG.read_text(encoding="utf-8", errors="replace").splitlines()
    path_re = re.compile(r"(/mnt/jellyfin/media/.+?\.(?:mkv|mp4))")
    resolved: set[str] = set()
    for line in lines:
        if not any(m in line for m in _LG_DONE):
            continue
        m = path_re.search(line)
        if m:
            resolved.add(m.group(1))
    if not resolved:
        return 0
    kept: list[str] = []
    dropped = 0
    for line in lines:
        m = path_re.search(line)
        if m and m.group(1) in resolved and any(n in line for n in _LG_NOISE):
            dropped += 1
            continue
        kept.append(line)
    if dropped:
        rotate_log_file(LG_LOG)
        LG_LOG.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
        append_recovery_log(f"scrubbed {dropped} stale LG log line(s)", tag="prune")
    return dropped


def main() -> int:
    removed = prune_dated_logs(STALL_LOG_DIR, "recovery-", keep_days=14)
    removed += prune_dated_logs(LOG_ROOT / "downloads", "download-", keep_days=14)
    removed += prune_numbered_service_logs(
        LOG_ROOT / "sonarr",
        re.compile(r"^(sonarr(?:\.debug)?)\.(\d+)\.txt$"),
        keep=7,
    )
    removed += prune_numbered_service_logs(
        LOG_ROOT / "radarr",
        re.compile(r"^((?:radarr(?:\.debug)?))\.(\d+)\.txt$"),
        keep=5,
    )
    arr_cfg = Path(os.environ.get("ARR_CONFIG_ROOT", Path.home() / "arr/config"))
    removed += prune_numbered_service_logs(
        arr_cfg / "prowlarr/logs",
        re.compile(r"^(prowlarr)\.(\d+)\.txt$"),
        keep=7,
    )
    removed += prune_qbit_rotations(keep=12)
    removed += prune_lg_tv_log_artifacts()
    removed += prune_jellyfin_server_logs(keep_days=10)
    rotate_log_file(STALL_LOG_DIR / "partial-series-cleanup.log")
    rotate_log_file(STALL_LOG_DIR / "torrent-library-cleanup.log")
    rotate_log_file(STALL_LOG_DIR / "sync-manual-deletes.log")
    rotate_log_file(STALL_LOG_DIR / "jellyfin-episode-images.log")
    rotate_log_file(STALL_LOG_DIR / "orphan-import.log")
    rotate_log_file(QBIT_LOG)
    trim_log_tail(LG_LOG)
    scrub_lg_resolved_log()
    if removed:
        append_recovery_log(f"pruned {removed} stack log file(s)/rotation(s)", tag="prune")
    return 0


if __name__ == "__main__":
    sys.exit(main())
