#!/usr/bin/env python3
"""Restore LAPSE-corrupted .eng.srt sidecars and re-sync safely."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR.parent / "lib"))
from arr_common import MEDIA_ROOT, VIDEO_EXTENSIONS, jellyfin_volume_ready  # noqa: E402
from lapse_sync import lapse_sync_after_subtitle  # noqa: E402
from sidecar_lapse_health import (  # noqa: E402
    prune_lapse_artifacts,
    queue_reseed_sidecar,
    restore_clean_sidecar,
    sidecar_is_corrupt,
)

LIBRARY_DIRS = ("movies", "series", "anime")


def video_for_eng_sidecar(eng: Path) -> Path | None:
    parent = eng.parent
    stem = eng.name[: -len(".eng.srt")]
    for ext in VIDEO_EXTENSIONS:
        video = parent / f"{stem}{ext}"
        if video.is_file():
            return video
    return None


def iter_corrupt_library_videos(root: Path):
    for name in LIBRARY_DIRS:
        base = root / name
        if not base.is_dir():
            continue
        for eng in base.rglob("*.eng.srt"):
            if not sidecar_is_corrupt(eng):
                continue
            video = video_for_eng_sidecar(eng)
            if video is not None:
                yield video


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="Max repairs per run (0 = all)")
    parser.add_argument("--no-lapse", action="store_true", help="Restore only; skip LAPSE re-sync")
    parser.add_argument("videos", nargs="*", type=Path, help="Optional video file(s)")
    args = parser.parse_args()

    if not jellyfin_volume_ready():
        print("skipped — jellyfin volume not ready")
        return 2

    if args.videos:
        targets = [p for p in args.videos if p.is_file()]
    else:
        targets = list(iter_corrupt_library_videos(MEDIA_ROOT))

    if args.limit > 0:
        targets = targets[: args.limit]

    stats = {"ok_already": 0, "restored": 0, "needs_fetch": 0, "lapse_ok": 0, "lapse_fail": 0}
    for video in targets:
        rel = video.relative_to(MEDIA_ROOT)
        result = restore_clean_sidecar(video, dry_run=args.dry_run)
        stats[result.action] = stats.get(result.action, 0) + 1
        line = f"{rel}\t{result.action}"
        if result.source:
            line += f"\t{result.source}"
        print(line)

        if result.action == "needs_fetch" and not args.dry_run:
            queue_reseed_sidecar(video)
            continue
        if result.action != "restored" or args.dry_run or args.no_lapse:
            continue
        if lapse_sync_after_subtitle(video):
            stats["lapse_ok"] += 1
        else:
            stats["lapse_fail"] += 1

    print(
        "summary "
        + " ".join(f"{k}={v}" for k, v in sorted(stats.items()) if v)
        + f" scanned={len(targets)}"
    )
    if not args.dry_run and not args.videos:
        print(f"pruned_artifacts={prune_lapse_artifacts(MEDIA_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())