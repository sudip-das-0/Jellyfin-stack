"""LAPSE subtitle sync after a sidecar is written; then refresh Jellyfin."""
from __future__ import annotations

import time
import urllib.parse
import urllib.request
from pathlib import Path

from arr_common import JELLYFIN_MNT, JELLYFIN_URL, MEDIA_ROOT
from jellyfin_api import api_key, jellyfin_json
from jellyfin_db_lib import db, lookup_ids_by_path


def host_path_to_jellyfin_media(path: Path | str) -> str:
    p = Path(path)
    text = str(p)
    if text.startswith("/data/media/"):
        return f"/media/{text[len('/data/media/'):]}"
    try:
        rel = p.resolve().relative_to(MEDIA_ROOT)
        return f"/media/{rel.as_posix()}"
    except ValueError:
        try:
            rel = p.resolve().relative_to(JELLYFIN_MNT / "media")
            return f"/media/{rel.as_posix()}"
        except ValueError:
            return text


def media_path_to_video(media_path: str) -> Path | None:
    media_path = media_path.strip()
    if not media_path:
        return None
    if media_path.startswith("/media/"):
        host = JELLYFIN_MNT / media_path[len("/media/") :]
    elif media_path.startswith("/data/media/"):
        host = JELLYFIN_MNT / media_path[len("/data/media/") :]
    else:
        host = Path(media_path)
    return host if host.is_file() else None


def jellyfin_item_id_for_video(video: Path) -> str | None:
    """Resolve Movie/Episode id by exact library path (API /Items?Path= returns folders)."""
    video = video.resolve()
    media = host_path_to_jellyfin_media(video)
    ids: list[str] = []
    try:
        with db() as conn:
            ids = lookup_ids_by_path(conn, str(video))
            if not ids:
                ids = lookup_ids_by_path(conn, media)
    except OSError:
        ids = []
    if ids:
        return ids[0]

    folder = urllib.parse.quote(video.parent.name, safe="")
    try:
        data = jellyfin_json(
            f"/Items?IncludeItemTypes=Movie,Episode&Recursive=true"
            f"&SearchTerm={folder}&Limit=30"
        )
    except Exception:
        return None
    name = video.name
    for it in data.get("Items", []) or []:
        path = (it.get("Path") or "").replace("\\", "/")
        if path.endswith(name) or name in path:
            iid = it.get("Id")
            if iid:
                return str(iid)
    return None


def lapse_sync_item(item_id: str, *, timeout: int = 900) -> dict | None:
    try:
        return jellyfin_json(
            "/Lapse/Sync",
            method="POST",
            body={"itemId": item_id},
            timeout=timeout,
        )
    except Exception:
        return None


def jellyfin_refresh_folder_for_video(video: Path) -> None:
    token = api_key("scan-script")
    item_id = jellyfin_item_id_for_video(video)
    if item_id:
        try:
            urllib.request.urlopen(
                urllib.request.Request(
                    f"{JELLYFIN_URL}/Items/{item_id}/Refresh"
                    "?ReplaceAllMetadata=false&ReplaceAllImages=false",
                    method="POST",
                    headers={"Authorization": f'MediaBrowser Token="{token}"'},
                ),
                timeout=60,
            )
            return
        except OSError:
            pass
    folder = urllib.parse.quote(str(video.parent), safe="/:")
    try:
        urllib.request.urlopen(
            urllib.request.Request(
                f"{JELLYFIN_URL}/Library/Refresh?Path={folder}",
                method="POST",
                headers={"Authorization": f'MediaBrowser Token="{token}"'},
            ),
            timeout=60,
        )
    except OSError:
        pass


def lapse_sync_after_subtitle(
    video: Path, *, timeout: int = 900, refresh_wait: float = 8.0
) -> bool:
    """Pick up the sidecar in Jellyfin; attempt LAPSE once; refresh again for the UI.

    Return value is LAPSE success only. Jellyfin is refreshed before and after LAPSE
    even when lookup or sync fails, so external ``.eng.srt`` should still show up.
    """
    jellyfin_refresh_folder_for_video(video)
    ok = False
    try:
        if refresh_wait > 0:
            time.sleep(refresh_wait)
        item_id = jellyfin_item_id_for_video(video)
        if item_id:
            result = lapse_sync_item(item_id, timeout=timeout)
            ok = isinstance(result, dict) and bool(result.get("Success"))
    finally:
        jellyfin_refresh_folder_for_video(video)
    return ok