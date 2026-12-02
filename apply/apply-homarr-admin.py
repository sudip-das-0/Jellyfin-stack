#!/usr/bin/env python3
"""Ensure Homarr credentials match HOMARR_ADMIN_* in scripts/.env (LAN weak passwords OK)."""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
import subprocess
import sys
from pathlib import Path

try:
    import bcrypt
except ImportError:
    print("apply-homarr-admin: install python3-bcrypt on the host", file=sys.stderr)
    sys.exit(1)

IN_DB_CONTAINER = os.environ.get("HOMARR_DB_WRITER") == "1"
ROOT = (
    Path(__file__).resolve().parents[1]
    if not IN_DB_CONTAINER
    else Path(os.environ.get("SCRIPTS_ROOT", "/mnt/jellyfin/scripts"))
)
DB_PATH = Path(os.environ.get("HOMARR_DB_PATH", ROOT / "homarr" / "appdata" / "db" / "db.sqlite"))
CLAIM_KEY = "__onboarding_claim"
CREDENTIALS_ADMIN_GROUP = "credentials-admin"


def create_id() -> str:
    alphabet = "abcdefghijklmnopqrstuvwxyz0123456789"
    return "".join(secrets.choice(alphabet) for _ in range(24))


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=10)).decode()


def connect() -> sqlite3.Connection:
    if not DB_PATH.is_file():
        sys.exit(f"Homarr database missing: {DB_PATH}")
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def user_count(con: sqlite3.Connection) -> int:
    return con.execute("SELECT COUNT(*) FROM user").fetchone()[0]


def find_user_by_name(con: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    return con.execute(
        "SELECT id, name FROM user WHERE lower(name) = lower(?)", (name,)
    ).fetchone()


def seed_admin(con: sqlite3.Connection, username: str, password: str) -> None:
    pw_hash = hash_password(password)
    user_id = create_id()
    group_id = create_id()
    max_pos = con.execute('SELECT COALESCE(MAX(position), 0) FROM "group"').fetchone()[0]

    con.execute("BEGIN")
    try:
        con.execute(
            """
            INSERT INTO user (id, name, email, email_verified, provider, color_scheme, password)
            VALUES (?, ?, NULL, NULL, 'credentials', 'dark', ?)
            """,
            (user_id, username.lower(), pw_hash),
        )
        con.execute(
            """
            INSERT INTO "group" (id, name, owner_id, position)
            VALUES (?, ?, ?, ?)
            """,
            (group_id, CREDENTIALS_ADMIN_GROUP, user_id, max_pos + 1),
        )
        con.execute(
            "INSERT INTO groupPermission (group_id, permission) VALUES (?, 'admin')",
            (group_id,),
        )
        con.execute(
            "INSERT INTO groupMember (group_id, user_id) VALUES (?, ?)",
            (group_id, user_id),
        )
        mark_onboarding_complete(con)
        con.commit()
    except Exception:
        con.rollback()
        raise


def ensure_home_board(con: sqlite3.Connection) -> None:
    board_name = os.environ.get("HOMARR_BOARD_NAME", "Media-stack")
    row = con.execute(
        """
        SELECT id FROM board
        WHERE name IN (?, 'dashboard')
        ORDER BY CASE name WHEN ? THEN 0 ELSE 1 END
        LIMIT 1
        """,
        (board_name, board_name),
    ).fetchone()
    if not row:
        row = con.execute("SELECT id FROM board LIMIT 1").fetchone()
    if not row:
        return
    setting = con.execute(
        "SELECT value FROM serverSetting WHERE setting_key = 'board'"
    ).fetchone()
    if not setting:
        return
    try:
        parsed = json.loads(setting[0])
    except json.JSONDecodeError:
        return
    inner = parsed.get("json", parsed)
    if inner.get("homeBoardId"):
        return
    inner["homeBoardId"] = row[0]
    inner["mobileHomeBoardId"] = row[0]
    con.execute(
        "UPDATE serverSetting SET value = ? WHERE setting_key = 'board'",
        (json.dumps({"json": inner}),),
    )


def mark_onboarding_complete(con: sqlite3.Connection) -> None:
    con.execute(
        "UPDATE onboarding SET previous_step = step, step = 'finish' WHERE step != 'finish'"
    )
    con.execute("DELETE FROM serverSetting WHERE setting_key = ?", (CLAIM_KEY,))
    ensure_home_board(con)


def update_password(con: sqlite3.Connection, user_id: str, password: str) -> None:
    pw_hash = hash_password(password)
    con.execute("UPDATE user SET password = ? WHERE id = ?", (pw_hash, user_id))
    mark_onboarding_complete(con)
    con.commit()


def run_db_writer_in_container(username: str, password: str) -> None:
    subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "-v",
            f"{ROOT / 'homarr' / 'appdata'}:/appdata:rw",
            "-e",
            f"HOMARR_ADMIN_USER={username}",
            "-e",
            f"HOMARR_ADMIN_PASSWORD={password}",
            "-e",
            "HOMARR_DB_PATH=/appdata/db/db.sqlite",
            "-e",
            "HOMARR_DB_WRITER=1",
            "-e",
            f"SCRIPTS_ROOT={ROOT}",
            "-v",
            f"{Path(__file__).resolve()}:/apply.py:ro",
            "python:3.12-slim-bookworm",
            "bash",
            "-c",
            "pip install -q bcrypt && python /apply.py",
        ],
        check=True,
    )


def main() -> int:
    username = os.environ.get("HOMARR_ADMIN_USER", "").strip()
    password = os.environ.get("HOMARR_ADMIN_PASSWORD", "")
    if not username or not password:
        print("Set HOMARR_ADMIN_USER and HOMARR_ADMIN_PASSWORD in scripts/.env", file=sys.stderr)
        return 1

    need_docker_db = not IN_DB_CONTAINER and (
        not os.access(DB_PATH.parent, os.W_OK) or not os.access(DB_PATH, os.W_OK)
    )
    if need_docker_db and not DB_PATH.is_file():
        print(f"Homarr database missing: {DB_PATH}", file=sys.stderr)
        return 1

    if not IN_DB_CONTAINER:
        subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                str(ROOT / "docker-compose.yml"),
                "--env-file",
                str(ROOT / ".env"),
                "stop",
                "homarr",
            ],
            cwd=ROOT,
            check=False,
            capture_output=True,
        )
        if need_docker_db:
            run_db_writer_in_container(username, password)
            subprocess.run(
                [
                    "docker",
                    "compose",
                    "-f",
                    str(ROOT / "docker-compose.yml"),
                    "--env-file",
                    str(ROOT / ".env"),
                    "restart",
                    "homarr",
                ],
                cwd=ROOT,
                check=True,
            )
            print(f"Homarr credentials synced: {username} (http://127.0.0.1:7575)")
            return 0

    con = connect()
    try:
        existing = find_user_by_name(con, username)
        if existing:
            update_password(con, existing["id"], password)
            action = "updated"
        elif user_count(con) == 0:
            seed_admin(con, username, password)
            action = "created"
        else:
            print(
                "Homarr already has users; set HOMARR_ADMIN_USER to an existing name or reset homarr/appdata",
                file=sys.stderr,
            )
            return 1
    finally:
        con.close()

    if not IN_DB_CONTAINER:
        subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                str(ROOT / "docker-compose.yml"),
                "--env-file",
                str(ROOT / ".env"),
                "restart",
                "homarr",
            ],
            cwd=ROOT,
            check=True,
        )
    print(f"Homarr credentials {action}: {username} (http://127.0.0.1:7575)")
    return 0


if __name__ == "__main__":
    sys.exit(main())