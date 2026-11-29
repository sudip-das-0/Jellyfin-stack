#!/usr/bin/env python3
"""Re-fetch English sidecars when LAPSE repair had no local backup (subliminal → LAPSE)."""
from __future__ import annotations

import sys
from pathlib import Path

import importlib.util

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR.parent / "lib"))

def _load_yify_module():
    path = SCRIPT_DIR / "download-movie-subs-yify.py"
    spec = importlib.util.spec_from_file_location("download_movie_subs_yify", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_yify = _load_yify_module()
download_subliminal = _yify.download_subliminal
download_subf2m = _yify.download_subf2m
download_for_video = _yify.download_for_video

from arr_common import STALL_LOG_DIR, load_media_lang_policy  # noqa: E402
from lapse_sync import lapse_sync_after_subtitle, media_path_to_video  # noqa: E402
from sidecar_lapse_health import remove_corrupt_sidecar, sidecar_is_corrupt  # noqa: E402

QUEUE = STALL_LOG_DIR / "reseed-english-sidecar.queue"


def main() -> int:
    if not QUEUE.is_file():
        return 0
    lines = [ln.strip() for ln in QUEUE.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    if not lines:
        return 0
    remaining: list[str] = []
    mlp = load_media_lang_policy()
    ok = fail = 0
    for media in lines:
        video = media_path_to_video(media)
        if not video:
            remaining.append(media)
            fail += 1
            print(f"{media}\tfail_path_missing")
            continue
        sidecar = mlp.canonical_sidecar_path(video)
        if sidecar.is_file() and not sidecar_is_corrupt(sidecar):
            ok += 1
            continue
        remove_corrupt_sidecar(sidecar)
        status = download_subf2m(video)
        if not any(p.startswith("ok") for p in status.split(";")):
            status = download_for_video(video)
        if not str(status).startswith("ok"):
            status = download_subliminal(video)
        if not str(status).startswith("ok"):
            remaining.append(media)
            fail += 1
            print(f"{media}\t{status}")
            continue
        if sidecar_is_corrupt(sidecar):
            remaining.append(media)
            fail += 1
            print(f"{media}\tfail_still_corrupt")
            continue
        if lapse_sync_after_subtitle(video):
            ok += 1
            print(f"{media}\tok_reseed_lapse")
        else:
            ok += 1
            print(f"{media}\tok_reseed_no_lapse")
    try:
        if remaining:
            QUEUE.write_text("\n".join(remaining) + "\n", encoding="utf-8")
        else:
            QUEUE.unlink(missing_ok=True)
    except OSError:
        pass
    print(f"reseed summary ok={ok} fail={fail}")
    return 0 if not remaining else 1


if __name__ == "__main__":
    raise SystemExit(main())