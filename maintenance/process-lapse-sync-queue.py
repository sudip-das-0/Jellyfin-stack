#!/usr/bin/env python3
"""LAPSE-sync each queued video path (paths passed on argv after queue_drain)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from lapse_sync import lapse_sync_after_subtitle, media_path_to_video  # noqa: E402


def main() -> int:
    failed = 0
    for line in sys.argv[1:]:
        line = line.strip()
        if not line:
            continue
        video = media_path_to_video(line)
        if not video:
            continue
        if not lapse_sync_after_subtitle(video):
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())