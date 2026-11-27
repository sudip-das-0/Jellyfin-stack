#!/usr/bin/env python3
"""Push OPENSUBTITLES_* from scripts/.env into Bazarr config (not in git)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from arr_common import BAZARR_CONFIG  # noqa: E402
from stack_env import opensubtitles_from_env, sync_opensubtitles_to_bazarr_config  # noqa: E402


def main() -> int:
    user, password, _ = opensubtitles_from_env()
    if not user or not password:
        print("sync-secrets: skip (set OPENSUBTITLES_USERNAME/PASSWORD in scripts/.env)", file=sys.stderr)
        return 0
    if not BAZARR_CONFIG.is_file():
        print(f"sync-secrets: missing {BAZARR_CONFIG}", file=sys.stderr)
        return 1
    sync_opensubtitles_to_bazarr_config(BAZARR_CONFIG)
    print("sync-secrets: opensubtitlescom synced from .env → Bazarr config")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())