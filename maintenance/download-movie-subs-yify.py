#!/usr/bin/env python3
"""Download English .eng.srt sidecars (YIFY → subf2m → subliminal) for movies missing subs."""
from __future__ import annotations

import argparse
import re
import sys
import io
import subprocess
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR.parent / "lib"))
from arr_common import MEDIA_ROOT, load_media_lang_policy  # noqa: E402
from lapse_sync import lapse_sync_after_subtitle  # noqa: E402
from subf2m_fetch import download_subf2m_srt  # noqa: E402

VIDEO_SUFFIXES = {".mkv", ".mp4", ".m4v"}
YIFY_SLUG = re.compile(r'href="(/subtitles/([^"]+-english-yify-\d+))"', re.I)
YIFY_RELEASE = re.compile(
    r'href="(/subtitles/[^"]+-english-yify-\d+)"[^>]*>.*?subtitle</span>\s*([^<]+)',
    re.I | re.S,
)
UA = "Mozilla/5.0 (compatible; jellyfin-stack/1.0)"


def fetch(url: str, *, referer: str | None = None) -> bytes:
    headers = {"User-Agent": UA}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read()


def imdb_from_nfo(folder: Path) -> str | None:
    nfo = folder / "movie.nfo"
    if not nfo.is_file():
        return None
    try:
        text = nfo.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = re.search(r"<imdbid>\s*(tt\d+)\s*</imdbid>", text, re.I)
    if m:
        return m.group(1).lower()
    try:
        root = ET.fromstring(text)
        el = root.find("imdbid")
        if el is not None and el.text and el.text.strip().lower().startswith("tt"):
            return el.text.strip().lower()
    except ET.ParseError:
        pass
    return None


def pick_english_slug(html: str, video: Path) -> tuple[str, str] | None:
    stem = video.stem.lower()
    wants_yts = "yts" in stem
    wants_bluray = "bluray" in stem
    releases: dict[str, str] = {}
    for m in YIFY_RELEASE.finditer(html):
        releases[m.group(1)] = m.group(2).strip().lower()
    candidates: list[tuple[int, str, str]] = []
    for m in YIFY_SLUG.finditer(html):
        path, slug = m.group(1), m.group(2)
        rel = releases.get(path, slug.replace("-", " "))
        score = 0
        if wants_yts and "yts" in rel:
            score += 40
        if wants_bluray and "bluray" in rel:
            score += 20
        if "1080p" in stem and "1080p" in rel:
            score += 10
        if "webrip" in rel and "webrip" in stem:
            score += 15
        if "web-dl" in rel:
            score += 5
        candidates.append((score, slug, path))
    if not candidates:
        return None
    candidates.sort(key=lambda row: (-row[0], row[1]))
    return candidates


def try_yify_download(html: str, video: Path) -> str:
    candidates = pick_english_slug(html, video)
    if not candidates:
        return "fail_no_english_on_yify"
    last_err = ""
    zip_href = re.compile(r'href="(/subtitle/[^"]+\.zip)"', re.I)
    for _, slug, sub_path in candidates[:8]:
        sub_page = f"https://yifysubtitles.ch{sub_path}"
        zip_url = f"https://yifysubtitles.ch/subtitle/{slug}.zip"
        try:
            zip_data = fetch(zip_url, referer=sub_page)
            if zip_data[:2] != b"PK":
                page_html = fetch(sub_page, referer=sub_page).decode("utf-8", errors="replace")
                hrefs = zip_href.findall(page_html)
                if not hrefs:
                    last_err = "not_zip"
                    continue
                zip_url = f"https://yifysubtitles.ch{hrefs[0]}"
                zip_data = fetch(zip_url, referer=sub_page)
            if zip_data[:2] != b"PK":
                last_err = "not_zip"
                continue
            srt = extract_srt(zip_data)
            dest = install_srt(video, srt)
            finish_sidecar(video)
            return f"ok:{dest.name}:{len(srt)}B"
        except Exception as exc:
            last_err = str(exc)
    return f"fail_download:{last_err}"


def install_srt(video: Path, srt_bytes: bytes) -> Path:
    mlp = load_media_lang_policy()
    dest = mlp.canonical_sidecar_path(video)
    dest.write_bytes(srt_bytes)
    unsynced = video.with_suffix(".srt.unsynced")
    if not unsynced.is_file():
        unsynced.write_bytes(srt_bytes)
    return dest


def extract_srt(zip_data: bytes) -> bytes:
    with zipfile.ZipFile(io.BytesIO(zip_data)) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".srt")]
        if not names:
            raise ValueError("zip has no .srt")
        names.sort(key=lambda n: zf.getinfo(n).file_size, reverse=True)
        return zf.read(names[0])


def movies_missing_sidecars(movies_root: Path) -> list[Path]:
    mlp = load_media_lang_policy()
    out: list[Path] = []
    for path in movies_root.rglob("*"):
        if path.suffix.lower() not in VIDEO_SUFFIXES:
            continue
        if ".lgopt" in path.name or path.name.endswith(".lgstream.mkv"):
            continue
        canon = mlp.canonical_sidecar_path(path)
        if canon.is_file():
            continue
        has_eng = any(
            mlp.is_english_sidecar_variant(path.stem, s)
            for s in path.parent.glob(f"{path.stem}.*.srt")
        ) or (path.parent / f"{path.stem}.srt").is_file()
        if not has_eng:
            out.append(path)
    return sorted(out)


def finish_sidecar(video: Path) -> None:
    try:
        lapse_sync_after_subtitle(video)
    except OSError:
        pass


def download_subliminal(video: Path) -> str:
    venv = Path(__file__).resolve().parents[1] / ".venv-subsync" / "bin" / "subliminal"
    subliminal = venv if venv.is_file() else Path("/tmp/venv-subs/bin/subliminal")
    if not subliminal.is_file():
        return "fail_no_subliminal"
    cwd = video.parent
    before = set(cwd.glob("*.srt"))
    try:
        subprocess.run(
            [str(subliminal), "download", "-l", "en", "-p", "opensubtitlescom", "-p", "podnapisi", "-p", "napiprojekt", str(video)],
            cwd=cwd,
            check=False,
            capture_output=True,
            text=True,
            timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"fail_subliminal:{exc}"
    after = set(cwd.glob("*.srt")) - before
    if not after:
        return "fail_subliminal:empty"
    src = max(after, key=lambda p: p.stat().st_size)
    mlp = load_media_lang_policy()
    dest = mlp.canonical_sidecar_path(video)
    if src.suffix.lower() == ".ass":
        out = dest
        try:
            subprocess.run(
                [
                    "docker",
                    "exec",
                    "jellyfin",
                    "/usr/lib/jellyfin-ffmpeg/ffmpeg",
                    "-y",
                    "-i",
                    f"/media/movies/{video.parent.name}/{src.name}",
                    str(out.with_suffix(".docker.srt")),
                ],
                check=False,
                capture_output=True,
                timeout=120,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        docker_srt = video.parent / f"{video.stem}.docker.srt"
        if docker_srt.is_file():
            docker_srt.replace(dest)
            src.unlink(missing_ok=True)
        else:
            return "fail_subliminal:ass_convert"
    elif src != dest:
        src.replace(dest)
    finish_sidecar(video)
    return f"ok_subliminal:{dest.name}"


def download_subf2m(video: Path) -> str:
    status, srt = download_subf2m_srt(video)
    if srt is None:
        return status
    dest = install_srt(video, srt)
    finish_sidecar(video)
    return f"{status}:{dest.name}"


def download_for_video(video: Path, *, dry_run: bool) -> str:
    imdb = imdb_from_nfo(video.parent)
    if not imdb:
        return "skip_no_imdb"
    page_url = f"https://yifysubtitles.ch/movie-imdb/{imdb}"
    if dry_run:
        return f"would_fetch {imdb} for {video.name}"
    try:
        html = fetch(page_url).decode("utf-8", errors="replace")
    except OSError as exc:
        return f"fail_fetch:{exc}"
    return try_yify_download(html, video)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--movies-root", type=Path, default=MEDIA_ROOT / "movies")
    parser.add_argument(
        "videos",
        nargs="*",
        type=Path,
        help="Specific movie files to process (default: all missing sidecars under movies-root)",
    )
    args = parser.parse_args()
    if args.videos:
        mlp = load_media_lang_policy()
        missing: list[Path] = []
        for video in args.videos:
            if video.suffix.lower() not in VIDEO_SUFFIXES:
                continue
            canon = mlp.canonical_sidecar_path(video)
            if canon.is_file():
                continue
            missing.append(video)
    else:
        missing = movies_missing_sidecars(args.movies_root)
    print(f"missing_sidecars={len(missing)}")
    ok = fail = 0
    for video in missing:
        result = download_for_video(video, dry_run=args.dry_run)
        if not args.dry_run and not result.startswith("ok"):
            subf2m = download_subf2m(video)
            result = f"{result};{subf2m}"
        if not args.dry_run and not any(p.startswith("ok") for p in result.split(";")):
            result = f"{result};{download_subliminal(video)}"
        rel = video.relative_to(MEDIA_ROOT)
        print(f"{rel}\t{result}")
        if "ok" in result.split(";")[0] or result.startswith("would_") or ";ok" in result:
            ok += 1
        else:
            fail += 1
    print(f"summary ok={ok} fail={fail}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())