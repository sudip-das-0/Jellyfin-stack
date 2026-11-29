"""Detect and repair LAPSE-corrupted English sidecars (stacked / overlapping cues)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from arr_common import MEDIA_ROOT, STALL_LOG_DIR, load_media_lang_policy

_TIME_LINE = re.compile(
    r"^(\d{2}):(\d{2}):(\d{2}),(\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2}),(\d{3})\s*$",
    re.M,
)


def _ts(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def cue_times(text: str) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for m in _TIME_LINE.finditer(text):
        out.append((_ts(*m.group(1, 2, 3, 4)), _ts(*m.group(5, 6, 7, 8))))
    return out


def is_lapse_corrupted_srt(text: str) -> bool:
    """True when cues in the first ~5 minutes are heavily stacked (bad LAPSE merge)."""
    cues = cue_times(text)
    if len(cues) < 15:
        return False
    window = [(s, e) for s, e in cues if s <= 300.0] or cues[: min(120, len(cues))]
    if len(window) < 10:
        return False
    identical_starts = sum(
        1 for i in range(1, len(window)) if abs(window[i][0] - window[i - 1][0]) < 0.001
    )
    if identical_starts >= 8:
        return True
    overlaps = sum(
        1 for i in range(1, len(window)) if window[i][0] < window[i - 1][1] - 0.08
    )
    return overlaps >= 10 and overlaps / (len(window) - 1) >= 0.25


def read_srt_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def sidecar_is_corrupt(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        return is_lapse_corrupted_srt(read_srt_text(path))
    except OSError:
        return False


def unsynced_path(video: Path) -> Path:
    return video.with_suffix(".srt.unsynced")


def restore_source_candidates(video: Path) -> list[Path]:
    stem = video.stem
    parent = video.parent
    names = (
        f"{stem}.srt.unsynced",
        f"{stem}.srt.bak",
        f"{stem}.eng.srt.bak",
    )
    out: list[Path] = []
    for name in names:
        path = parent / name
        if path.is_file() and not sidecar_is_corrupt(path):
            out.append(path)
    for srt in sorted(parent.glob(f"{stem}*.srt")):
        if srt.name.endswith(".eng.srt") or ".bak" in srt.name or srt.name.endswith(".unsynced"):
            continue
        if not sidecar_is_corrupt(srt):
            out.append(srt)
    return out


def ensure_pre_lapse_backup(video: Path, *, sidecar: Path | None = None) -> Path | None:
    """Keep one clean ``.srt.unsynced`` before LAPSE runs (created from current sidecar if needed)."""
    mlp = load_media_lang_policy()
    sidecar = sidecar or mlp.canonical_sidecar_path(video)
    backup = unsynced_path(video)
    if backup.is_file() and not sidecar_is_corrupt(backup):
        return backup
    if not sidecar.is_file() or sidecar_is_corrupt(sidecar):
        for src in restore_source_candidates(video):
            if src == sidecar:
                continue
            if not backup.is_file() or sidecar_is_corrupt(backup):
                shutil.copy2(src, backup)
            return backup if not sidecar_is_corrupt(backup) else None
        return None
    shutil.copy2(sidecar, backup)
    return backup


def extract_embedded_english_sidecar(video: Path, dest: Path) -> bool:
    if not video.is_file():
        return False
    try:
        proc = subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(video)],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if proc.returncode != 0 or not proc.stdout:
        return False
    try:
        streams = json.loads(proc.stdout).get("streams") or []
    except json.JSONDecodeError:
        return False
    mlp = load_media_lang_policy()
    picks = mlp.pick_sidecar_subtitles(streams)
    if not picks:
        return False
    idx, _ = picks[0]
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-nostdin",
                "-i",
                str(video),
                "-map",
                f"0:{idx}",
                "-c:s",
                "srt",
                str(dest),
            ],
            capture_output=True,
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0 and dest.is_file() and dest.stat().st_size > 64


@dataclass
class SidecarRepairResult:
    action: str
    source: str | None = None


def remove_corrupt_sidecar(sidecar: Path) -> bool:
    """Delete the sidecar when it matches LAPSE stacked-cue corruption."""
    if not sidecar.is_file():
        return False
    if not sidecar_is_corrupt(sidecar):
        return False
    try:
        sidecar.unlink()
        return True
    except OSError:
        return False


def prune_lapse_artifacts(media_root: Path) -> int:
    """Remove corrupt backups and legacy ``.bad-lapse-*`` copies from the library tree."""
    removed = 0
    if not media_root.is_dir():
        return 0
    for pattern in ("*.bad-lapse-*", "*.eng.srt.bak"):
        for path in media_root.rglob(pattern):
            if pattern.endswith(".bak") and not sidecar_is_corrupt(path):
                continue
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def restore_clean_sidecar(video: Path, *, dry_run: bool = False) -> SidecarRepairResult:
    mlp = load_media_lang_policy()
    sidecar = mlp.canonical_sidecar_path(video)
    if not sidecar_is_corrupt(sidecar):
        return SidecarRepairResult("ok_already")

    source: Path | None = None
    for candidate in restore_source_candidates(video):
        source = candidate
        break
    if source is None:
        tmp = sidecar.with_suffix(".extracted.srt")
        if not dry_run and extract_embedded_english_sidecar(video, tmp):
            if not sidecar_is_corrupt(tmp):
                source = tmp

    if source is None:
        if not dry_run:
            remove_corrupt_sidecar(sidecar)
        return SidecarRepairResult("needs_fetch")

    if not dry_run:
        remove_corrupt_sidecar(sidecar)
        shutil.copy2(source, sidecar)
        unsynced = unsynced_path(video)
        if not unsynced.is_file() or sidecar_is_corrupt(unsynced):
            shutil.copy2(source, unsynced)
        if source.name.endswith(".extracted.srt"):
            source.unlink(missing_ok=True)
    return SidecarRepairResult("restored", source.name)


def queue_reseed_sidecar(video: Path) -> None:
    try:
        rel = video.resolve().relative_to(MEDIA_ROOT)
        media_path = f"/media/{rel.as_posix()}"
    except ValueError:
        media_path = str(video)
    queue = STALL_LOG_DIR / "reseed-english-sidecar.queue"
    queue.parent.mkdir(parents=True, exist_ok=True)
    line = f"{media_path}\n"
    try:
        existing = queue.read_text(encoding="utf-8", errors="replace") if queue.is_file() else ""
        if line.strip() not in {ln.strip() for ln in existing.splitlines()}:
            with queue.open("a", encoding="utf-8") as fh:
                fh.write(line)
    except OSError:
        pass