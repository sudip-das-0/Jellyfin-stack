"""Download English subtitles from subf2m.co (no OpenSubtitles login)."""
from __future__ import annotations

import io
import re
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

UA = "Mozilla/5.0 (compatible; jellyfin-stack/1.0)"
_BASE = "https://subf2m.co"
_EN_LINK = re.compile(r"""href=['"](/subtitles/[^'"]+/english/\d+)['"]""", re.I)
_DOWNLOAD = re.compile(r"""href=['"]([^'"]+/download)['"]""", re.I)


def _fetch(url: str) -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": UA, "Referer": _BASE},
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read()


def _slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode("ascii")
    text = text.lower().replace("'", "")
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-")


def _title_year_from_nfo(folder: Path) -> tuple[str | None, int | None]:
    nfo = folder / "movie.nfo"
    if not nfo.is_file():
        return None, None
    try:
        text = nfo.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None, None
    m = re.search(r"<title>\s*([^<]+)\s*</title>", text, re.I)
    title = m.group(1).strip() if m else None
    y = re.search(r"<year>\s*(\d{4})\s*</year>", text, re.I)
    year = int(y.group(1)) if y else None
    if title is None:
        try:
            root = ET.fromstring(text)
            el = root.find("title")
            if el is not None and el.text:
                title = el.text.strip()
            el = root.find("year")
            if el is not None and el.text and el.text.strip().isdigit():
                year = int(el.text.strip())
        except ET.ParseError:
            pass
    return title, year


def subf2m_slug_candidates(folder: Path) -> list[str]:
    slugs: list[str] = []
    seen: set[str] = set()

    def add(s: str) -> None:
        s = s.strip("-")
        if s and s not in seen:
            seen.add(s)
            slugs.append(s)

    m = re.match(r"^(.+?)\s*\((\d{4})\)\s*$", folder.name)
    folder_title, folder_year = (m.group(1), int(m.group(2))) if m else (folder.name, None)
    nfo_title, nfo_year = _title_year_from_nfo(folder)
    year = nfo_year or folder_year

    for title in filter(None, {nfo_title, folder_title}):
        if year:
            add(_slugify(f"{title} {year}"))
            add(f"{_slugify(title)}-{year}")
        add(_slugify(title))
    return slugs


def _score_release(page_html: str, video: Path) -> int:
    stem = video.stem.lower()
    low = page_html.lower()
    score = 0
    if "bluray" in stem and "bluray" in low:
        score += 25
    if "1080" in stem and "1080" in low:
        score += 15
    if "web-dl" in stem and "web-dl" in low:
        score += 15
    if "webrip" in stem and "webrip" in low:
        score += 10
    if "yts" in stem and "yts" in low:
        score += 10
    return score


def fetch_english_srt(folder: Path, video: Path) -> bytes:
    last_err = "no_page"
    for slug in subf2m_slug_candidates(folder):
        eng_url = f"{_BASE}/subtitles/{slug}/english"
        try:
            html = _fetch(eng_url).decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            last_err = f"http_{exc.code}:{slug}"
            continue
        except OSError as exc:
            last_err = str(exc)
            continue
        if "404" in html[:500] and "not found" in html.lower():
            continue
        links = _EN_LINK.findall(html)
        if not links:
            last_err = f"no_entries:{slug}"
            continue
        best_path = None
        best_score = -1
        for rel in links[:12]:
            try:
                sub_html = _fetch(f"{_BASE}{rel}").decode("utf-8", errors="replace")
            except OSError:
                continue
            sc = _score_release(sub_html, video)
            if sc > best_score:
                best_score = sc
                best_path = rel
        if best_path is None:
            best_path = links[0]
        try:
            sub_html = _fetch(f"{_BASE}{best_path}").decode("utf-8", errors="replace")
        except OSError as exc:
            last_err = str(exc)
            continue
        dm = _DOWNLOAD.search(sub_html)
        if not dm:
            last_err = "no_download_link"
            continue
        href = dm.group(1)
        dl_url = href if href.startswith("http") else f"{_BASE}{href}"
        data = _fetch(dl_url)
        if data[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                names = [n for n in zf.namelist() if n.lower().endswith(".srt")]
                if not names:
                    raise ValueError("zip has no srt")
                names.sort(key=lambda n: zf.getinfo(n).file_size, reverse=True)
                return zf.read(names[0])
        if b"-->" in data[:800]:
            return data
        last_err = "bad_payload"
    raise RuntimeError(last_err)


def download_subf2m_srt(video: Path) -> tuple[str, bytes | None]:
    try:
        srt = fetch_english_srt(video.parent, video)
    except Exception as exc:
        return f"fail_subf2m:{exc}", None
    return f"ok_subf2m:{len(srt)}B", srt