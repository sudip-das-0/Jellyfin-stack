#!/usr/bin/env python3
"""Jellyfin SQLite helpers: safe purge of movies/episodes and UserData sanitization.

Used by jellyfin-delete-guard.py, jellyfin-delete-webhook.py, manual/jellyfin/jellyfin-db-trim.sh.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))
from arr_common import JELLYFIN_DB, JELLYFIN_MNT  # noqa: E402

DB = Path(os.environ.get("JELLYFIN_DB", str(JELLYFIN_DB)))
HOST_ROOT = Path(os.environ.get("JELLYFIN_HOST_ROOT", str(JELLYFIN_MNT)))
MARKER = HOST_ROOT / ".jellyfin-external-drive"

# Jellyfin 10.11+ DetachUserDataInsteadOfDelete: watch history moves here during UI delete.
USERDATA_DETACH_PLACEHOLDER_ID = "00000000-0000-0000-0000-000000000001"

MEDIA_TYPES = ("%Movie%", "%Episode%")

# Known-good UserData keys (Jellyfin core + common plugins).
# Jellyfin 12 stores Continue Watching on the item-GUID CustomDataKey (same as
# ItemId, often different casing). TMDB/IMDb copies of that row break UI delete
# and are safe to drop; deleting the GUID row wipes resume progress.
ALLOWED_USERDATA_KEYS = frozenset(
    {
        "",
        "IntroSkipState",
        "introskipper",
    }
)

CHILD_TABLES: tuple[tuple[str, str], ...] = (
    ("UserData", "ItemId"),
    ("ItemValuesMap", "ItemId"),
    ("PeopleBaseItemMap", "ItemId"),
    ("BaseItemImageInfos", "ItemId"),
    ("BaseItemProviders", "ItemId"),
    ("BaseItemMetadataFields", "ItemId"),
    ("BaseItemTrailerTypes", "ItemId"),
    ("MediaStreamInfos", "ItemId"),
    ("Chapters", "ItemId"),
    ("KeyframeData", "ItemId"),
    ("AttachmentStreamInfos", "ItemId"),
    ("MediaSegments", "ItemId"),
    ("TrickplayInfos", "ItemId"),
)

ORPHAN_FK_PAIRS: tuple[tuple[str, str, str, str], ...] = (
    ("PeopleBaseItemMap", "ItemId", "BaseItems", "Id"),
    ("ItemValuesMap", "ItemId", "BaseItems", "Id"),
    ("AncestorIds", "ItemId", "BaseItems", "Id"),
    ("AncestorIds", "ParentItemId", "BaseItems", "Id"),
    ("BaseItemProviders", "ItemId", "BaseItems", "Id"),
    ("BaseItemImageInfos", "ItemId", "BaseItems", "Id"),
    ("UserData", "ItemId", "BaseItems", "Id"),
    ("KeyframeData", "ItemId", "BaseItems", "Id"),
    ("HomeSection", "DisplayPreferencesId", "DisplayPreferences", "Id"),
)


def media_library_mount_healthy() -> bool:
    """True only when the jellyfin media SSD is mounted and readable."""
    media = HOST_ROOT / "media"
    try:
        if not MARKER.is_file():
            return False
        if not media.is_dir():
            return False
        next(media.iterdir())
        return True
    except OSError:
        return False


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB, timeout=30)
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    """Open the Jellyfin DB and always close it."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def _is_missing_table(exc: sqlite3.OperationalError) -> bool:
    return "no such table" in str(exc).lower() or "no such column" in str(exc).lower()


def is_corrupt_userdata_key(key: str, item_id: str | None = None) -> bool:
    """True for duplicate provider-id rows, not the real watch-progress row."""
    if key in ALLOWED_USERDATA_KEYS:
        return False
    if item_id and key.casefold() == item_id.casefold():
        return False
    # Jellyfin 12's canonical progress row is CustomDataKey == ItemId (a UUID).
    if len(key) == 36 and key.count("-") == 4:
        return False
    if key.startswith("tt") and len(key) > 2:
        rest = key[2:]
        if rest.isdigit() or (rest.replace("0", "").isdigit() and rest):
            return True
    if key.isdigit():
        return True
    return False


def container_path_to_host(path: str) -> Path | None:
    if not path:
        return None
    if path.startswith("/media/"):
        return HOST_ROOT / "media" / path[len("/media/") :]
    if path.startswith("/mnt/jellyfin/"):
        return Path(path)
    return None


def ensure_userdata_detach_placeholder(conn: sqlite3.Connection) -> bool:
    """Create the virtual folder Jellyfin expects when detaching UserData on delete."""
    iid = USERDATA_DETACH_PLACEHOLDER_ID
    if conn.execute('SELECT 1 FROM "BaseItems" WHERE "Id" = ?', (iid,)).fetchone():
        return False
    conn.execute(
        """INSERT INTO "BaseItems" (
            "Id", "Name", "Type", "CleanName",
            "IsFolder", "IsInMixedFolder", "IsLocked", "IsMovie", "IsRepeat", "IsSeries", "IsVirtualItem",
            "DateCreated"
        ) VALUES (?, ?, ?, ?, 1, 0, 0, 0, 0, 0, 1, datetime('now'))""",
        (
            iid,
            "Placeholder",
            "MediaBrowser.Controller.Entities.Folder",
            "placeholder",
        ),
    )
    conn.commit()
    return True


def dedupe_userdata(conn: sqlite3.Connection) -> int:
    """Keep one UserData row per (ItemId, UserId, CustomDataKey); drop duplicates."""
    dupes = conn.execute(
        """SELECT "ItemId", "UserId", "CustomDataKey", MIN(rowid) AS keep_id, COUNT(*) AS c
           FROM "UserData"
           GROUP BY "ItemId", "UserId", "CustomDataKey"
           HAVING c > 1"""
    ).fetchall()
    if not dupes:
        return 0
    removed = 0
    for item_id, user_id, key, keep_id, _ in dupes:
        cur = conn.execute(
            """DELETE FROM "UserData"
               WHERE "ItemId" = ? AND "UserId" = ? AND "CustomDataKey" = ? AND rowid != ?""",
            (item_id, user_id, key, keep_id),
        )
        removed += cur.rowcount
    conn.commit()
    return removed


def clear_placeholder_userdata_conflicts(conn: sqlite3.Connection, item_id: str) -> int:
    """Drop placeholder UserData that would block Jellyfin from moving this item's rows on delete."""
    item_id = item_id.upper()
    rows = conn.execute(
        'SELECT "UserId", "CustomDataKey" FROM "UserData" WHERE "ItemId" = ?',
        (item_id,),
    ).fetchall()
    if not rows:
        return 0
    ph = USERDATA_DETACH_PLACEHOLDER_ID
    removed = 0
    for user_id, key in rows:
        cur = conn.execute(
            """DELETE FROM "UserData"
               WHERE "ItemId" = ? AND "UserId" = ? AND "CustomDataKey" = ?""",
            (ph, user_id, key),
        )
        removed += cur.rowcount
    if removed:
        conn.commit()
    return removed


def sanitize_userdata(
    conn: sqlite3.Connection,
    *,
    item_id: str | None = None,
) -> int:
    """Remove UserData rows whose CustomDataKey breaks Jellyfin's in-app delete."""
    if item_id:
        rows = conn.execute(
            "SELECT CustomDataKey FROM UserData WHERE ItemId = ?",
            (item_id.upper(),),
        ).fetchall()
        bad = [r[0] for r in rows if is_corrupt_userdata_key(r[0], item_id)]
        if not bad:
            return 0
        ph = ",".join("?" for _ in bad)
        cur = conn.execute(
            f"DELETE FROM UserData WHERE ItemId = ? AND CustomDataKey IN ({ph})",
            (item_id.upper(), *bad),
        )
        conn.commit()
        return cur.rowcount

    cur = conn.execute("SELECT ItemId, CustomDataKey FROM UserData")
    to_drop: list[tuple[str, str]] = []
    for iid, key in cur.fetchall():
        if is_corrupt_userdata_key(key, iid):
            to_drop.append((iid, key))
    if not to_drop:
        return 0
    conn.executemany(
        "DELETE FROM UserData WHERE ItemId = ? AND CustomDataKey = ?", to_drop
    )
    conn.commit()
    return len(to_drop)


def purge_baseitems(conn: sqlite3.Connection, item_ids: Iterable[str]) -> int:
    ids = [i.upper() for i in item_ids if i]
    if not ids:
        return 0
    ph = ",".join("?" for _ in ids)
    stmts: list[tuple[str, list[str]]] = [
        (f'DELETE FROM "{table}" WHERE "{col}" IN ({ph})', ids)
        for table, col in CHILD_TABLES
    ]
    stmts.append(
        (
            f'DELETE FROM "AncestorIds" WHERE "ItemId" IN ({ph}) OR "ParentItemId" IN ({ph})',
            ids + ids,
        )
    )
    for sql, params in stmts:
        try:
            conn.execute(sql, params)
        except sqlite3.OperationalError as exc:
            # Schema differs between Jellyfin versions; anything else is a real error.
            if not _is_missing_table(exc):
                raise
    cur = conn.execute(f'DELETE FROM "BaseItems" WHERE "Id" IN ({ph})', ids)
    conn.commit()
    return cur.rowcount


def lookup_ids_by_path(conn: sqlite3.Connection, raw_path: str) -> list[str]:
    """Resolve Jellyfin BaseItems ids for a container or host media path."""
    raw = (raw_path or "").strip()
    if not raw:
        return []
    candidates: set[str] = {raw}
    media_root = HOST_ROOT / "media"
    if raw.startswith("/media/"):
        hp = media_root / raw[len("/media/") :]
        candidates.add(str(hp))
    elif raw.startswith(str(HOST_ROOT)):
        p = Path(raw)
        try:
            rel = p.relative_to(media_root)
            candidates.add("/media/" + rel.as_posix())
        except ValueError:
            pass

    ids: list[str] = []
    seen: set[str] = set()
    for p in candidates:
        for row in conn.execute(
            'SELECT "Id" FROM "BaseItems" WHERE "Path" = ? AND (Type LIKE ? OR Type LIKE ?)',
            (p, *MEDIA_TYPES),
        ):
            iid = row[0]
            if iid not in seen:
                seen.add(iid)
                ids.append(iid)
    return ids


def media_file_missing(conn: sqlite3.Connection, item_id: str) -> bool | None:
    row = conn.execute(
        'SELECT Path, Type FROM "BaseItems" WHERE "Id" = ?',
        (item_id.upper(),),
    ).fetchone()
    if not row:
        return None
    path, typ = row
    if not path or not (typ.endswith("Movie") or typ.endswith("Episode")):
        return None
    hp = container_path_to_host(path)
    if not hp:
        return None
    return not hp.is_file()


def finish_delete(
    conn: sqlite3.Connection,
    *,
    item_id: str | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    """After UI delete: drop bad UserData and purge any leftover movie/episode row.

    A row is purged only when its media file is gone and the media mount is healthy,
    so an upgrade that reuses the same path never loses the new item.
    """
    result: dict[str, Any] = {
        "sanitized_userdata": 0,
        "purged_ids": [],
    }
    target_ids: list[str] = []
    if item_id:
        target_ids.append(item_id.upper())
    if path:
        for iid in lookup_ids_by_path(conn, path):
            if iid not in target_ids:
                target_ids.append(iid)

    for iid in list(target_ids):
        result["sanitized_userdata"] += sanitize_userdata(conn, item_id=iid)

    purge: list[str] = []
    if media_library_mount_healthy():
        # media_file_missing() is None for unknown ids, so no separate exists check.
        purge = [iid for iid in target_ids if media_file_missing(conn, iid) is True]

    if purge:
        purge_baseitems(conn, purge)
        result["purged_ids"] = purge
    return result


def _item_missing_on_disk(typ: str, path: str, *, unknown_path_missing: bool) -> bool:
    hp = container_path_to_host(path)
    if hp is None:
        return unknown_path_missing
    if hp.is_file():
        return False
    if typ.endswith("Series") or typ.endswith("Season"):
        return not hp.is_dir()
    return True


def collect_missing_baseitem_ids(
    conn: sqlite3.Connection,
    *,
    type_filter_sql: str = "",
    limit: int | None = None,
    unknown_path_missing: bool = False,
) -> list[str]:
    rows = conn.execute(
        f"""SELECT Id, Type, Path FROM BaseItems
           WHERE Path IS NOT NULL AND Path != '' {type_filter_sql}"""
    ).fetchall()
    missing: list[str] = []
    for item_id, typ, path in rows:
        if _item_missing_on_disk(typ, path, unknown_path_missing=unknown_path_missing):
            missing.append(item_id)
        if limit is not None and len(missing) >= limit:
            break
    return missing


def _purge_missing_baseitems(conn: sqlite3.Connection, item_ids: list[str]) -> int:
    if not item_ids:
        return 0
    for iid in item_ids:
        sanitize_userdata(conn, item_id=iid)
    purge_baseitems(conn, item_ids)
    return len(item_ids)


def purge_delete_ghosts(conn: sqlite3.Connection, *, limit: int = 100) -> int:
    """Remove movie/episode rows whose media file is gone (failed UI delete cleanup)."""
    if not media_library_mount_healthy():
        return 0
    missing = collect_missing_baseitem_ids(
        conn,
        type_filter_sql="AND (Type LIKE '%Movie%' OR Type LIKE '%Episode%')",
        limit=limit,
        unknown_path_missing=False,
    )
    return _purge_missing_baseitems(conn, missing)


def collect_empty_season_ids(conn: sqlite3.Connection, *, limit: int | None = None) -> list[str]:
    """Season rows with no episodes (UI delete of episodes often leaves these behind)."""
    rows = conn.execute(
        """SELECT se.Id, se.SeriesName, se.Name
           FROM BaseItems se
           WHERE se.Type LIKE '%Season%'
             AND NOT EXISTS (
               SELECT 1 FROM BaseItems e
               WHERE e.Type LIKE '%Episode%'
                 AND (e.ParentId = se.Id OR e.SeasonId = se.Id)
             )
           ORDER BY se.SeriesName, se.ParentIndexNumber"""
    ).fetchall()
    ids = [r[0] for r in rows]
    if limit is not None:
        ids = ids[:limit]
    return ids


def purge_empty_seasons(conn: sqlite3.Connection, *, limit: int = 50) -> int:
    """Drop season metadata that has zero episodes (un-deletable seasons in the UI)."""
    season_ids = collect_empty_season_ids(conn, limit=limit)
    if not season_ids:
        return 0
    for iid in season_ids:
        sanitize_userdata(conn, item_id=iid)
    purge_baseitems(conn, season_ids)
    prune_orphan_foreign_keys(conn)
    return len(season_ids)


def prune_orphan_foreign_keys(conn: sqlite3.Connection) -> int:
    deleted = 0
    cur = conn.execute(
        """DELETE FROM BaseItems WHERE ParentId IS NOT NULL AND ParentId != ''
           AND ParentId NOT IN (SELECT Id FROM BaseItems)"""
    )
    deleted += cur.rowcount
    for table, col, parent, pcol in ORPHAN_FK_PAIRS:
        cur = conn.execute(
            f'DELETE FROM "{table}" WHERE "{col}" NOT IN (SELECT "{pcol}" FROM "{parent}")'
        )
        deleted += cur.rowcount
    conn.commit()
    return deleted


_ID_KEYS = frozenset({"itemid", "id", "item_id"})
_PATH_KEYS = frozenset(
    {"path", "itempath", "filepath", "filename", "item_path", "file_path"}
)
_EVENT_KEYS = ("NotificationType", "notification_type", "Event", "event")
_MEDIA_PATH_MARKERS = ("/media/", "/mnt/jellyfin/media/")
_PATH_IN_TEXT = re.compile(r"(/mnt/jellyfin/media/[^\s\"'<>]+|/media/[^\s\"'<>]+)")


def _load_json(body: bytes) -> Any:
    try:
        return json.loads(body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None


def webhook_event(body: bytes) -> str:
    """NotificationType / Event name from a Jellyfin Webhook JSON body ('' if absent)."""
    data = _load_json(body)
    if not isinstance(data, dict):
        return ""
    for key in _EVENT_KEYS:
        val = data.get(key)
        if isinstance(val, str):
            return val
    return ""


def extract_webhook_targets(body: bytes) -> tuple[list[str], list[str]]:
    """Return de-duplicated (item_ids, paths) from a Jellyfin Webhook body.

    Item ids come from JSON id keys; paths come from JSON path keys, falling back to
    any library-looking path in the raw text (covers non-JSON templates).
    """
    item_ids: list[str] = []
    paths: list[str] = []
    seen_i: set[str] = set()
    seen_p: set[str] = set()

    def add_path(v: str) -> None:
        if v not in seen_p and any(m in v for m in _MEDIA_PATH_MARKERS):
            seen_p.add(v)
            paths.append(v)

    data = _load_json(body)
    stack: list[Any] = [data] if data is not None else []
    while stack:
        obj = stack.pop()
        if isinstance(obj, dict):
            for k, v in obj.items():
                kl = k.lower()
                if isinstance(v, str):
                    if kl in _ID_KEYS and len(v) >= 32 and v.count("-") >= 4:
                        uid = v.upper()
                        if uid not in seen_i:
                            seen_i.add(uid)
                            item_ids.append(uid)
                    if kl in _PATH_KEYS:
                        add_path(v)
                elif isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(obj, list):
            stack.extend(obj)

    for m in _PATH_IN_TEXT.finditer(body.decode("utf-8", errors="replace")):
        add_path(m.group(1))
    return item_ids, paths


def safe_media_path(raw: str) -> str | None:
    """Return raw if it is a plain absolute library path (no traversal), else None."""
    if not raw or "\x00" in raw or ".." in Path(raw).parts:
        return None
    if not raw.startswith(("/media/", "/data/media/", f"{HOST_ROOT}/media/")):
        return None
    return raw


def prepare_items_for_delete(conn: sqlite3.Connection, item_ids: Iterable[str]) -> int:
    """Prepare DB so Jellyfin UI delete does not hit UserData FK/UNIQUE errors."""
    ensure_userdata_detach_placeholder(conn)
    n = dedupe_userdata(conn)
    for iid in item_ids:
        n += sanitize_userdata(conn, item_id=iid)
        n += clear_placeholder_userdata_conflicts(conn, iid)
    return n


def prepare_library_deletes(conn: sqlite3.Connection) -> dict[str, int]:
    """Proactive hygiene before any in-app delete (maintenance / sanitize-all)."""
    created = ensure_userdata_detach_placeholder(conn)
    return {
        "placeholder_created": int(created),
        "userdata_deduped": dedupe_userdata(conn),
        "userdata_sanitized": sanitize_userdata(conn),
    }


def trim_missing_media_baseitems(conn: sqlite3.Connection) -> int:
    """Remove movie/episode (etc.) rows whose path does not exist on disk (Jellyfin stopped)."""
    if not media_library_mount_healthy():
        return 0
    missing = collect_missing_baseitem_ids(conn, unknown_path_missing=False)
    return _purge_missing_baseitems(conn, missing)
