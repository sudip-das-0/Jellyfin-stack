#!/usr/bin/env python3
"""Seed Homarr board: stack apps, integrations, Docker CPU/RAM widget, calendars, downloads."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from stack_env import load_stack_env_file  # noqa: E402

load_stack_env_file(ROOT / ".env", override=True)

HOMARR_URL = os.environ.get("HOMARR_URL", "http://127.0.0.1:7575").rstrip("/")
LAN_IP = os.environ.get("HOMARR_LAN_IP", "192.168.0.175")
BOARD_NAME = os.environ.get("HOMARR_BOARD_NAME", "Media-stack")
# Glances uses host networking; Homarr reaches it via the host gateway, not the bridge DNS name.
GLANCES_URL = os.environ.get("HOMARR_GLANCES_URL", "http://host.docker.internal:61208").rstrip("/")

APP_SPECS = [
    ("Jellyfin", "http://{lan}:8096", "jellyfin"),
    ("Seerr", "http://{lan}:5055", "jellyseerr"),
    ("Sonarr", "http://{lan}:8989", "sonarr"),
    ("Radarr", "http://{lan}:7878", "radarr"),
    ("Bazarr", "http://{lan}:6767", "bazarr"),
    ("Prowlarr", "http://{lan}:9696", "prowlarr"),
    ("qBittorrent", "http://{lan}:8080", "qbittorrent"),
]

# Removed from docker-compose; drop stale Homarr tiles on apply.
REMOVED_APP_NAMES = frozenset({"Portainer"})
REMOVED_APP_HREF_MARKERS = (":9000",)

ICON = "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/{icon}.png"
HOMARR_DB = ROOT / "homarr" / "appdata" / "db" / "db.sqlite"

SYSTEM_RESOURCES_OPTIONS = {
    "refreshInterval": "10",
    "hasShadow": True,
    "resourceLayout": "vertical",
    "subresourceLayout": "grid",
    "visibleCharts": ["cpu", "memory", "network"],
    "labelDisplayMode": "textWithIcon",
    "diskDisplayMode": "percentage",
}


def http_json(
    method: str,
    url: str,
    body: dict | None = None,
    headers: dict | None = None,
) -> dict:
    data = None if body is None else json.dumps(body).encode()
    hdr = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=data, headers=hdr, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read().decode()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as err:
        payload = err.read().decode()
        try:
            detail = json.loads(payload)
        except json.JSONDecodeError:
            detail = payload
        raise RuntimeError(f"{method} {url} -> {err.code}: {detail}") from err


def trpc(api_key: str, procedure: str, payload: dict | None = None) -> dict:
    return http_json(
        "POST",
        f"{HOMARR_URL}/api/trpc/{procedure}",
        {"json": payload},
        {"ApiKey": api_key},
    )["result"]["data"]["json"]


def rest(api_key: str, method: str, path: str, body: dict | None = None) -> dict:
    return http_json(method, f"{HOMARR_URL}{path}", body, {"ApiKey": api_key})


def trpc_via_cookie(jar: str, procedure: str, payload: dict) -> dict:
    out = subprocess.check_output(
        [
            "curl",
            "-sS",
            "-b",
            jar,
            "-X",
            "POST",
            f"{HOMARR_URL}/api/trpc/{procedure}",
            "-H",
            "Content-Type: application/json",
            "-d",
            json.dumps({"json": payload}),
        ],
        text=True,
    )
    return json.loads(out)["result"]["data"]["json"]


def login_session() -> str:
    jar = subprocess.check_output(["mktemp", "-u"], text=True).strip()
    csrf = json.loads(
        subprocess.check_output(
            ["curl", "-sS", "-c", jar, "-b", jar, f"{HOMARR_URL}/api/auth/csrf"],
            text=True,
        )
    )["csrfToken"]
    subprocess.run(
        [
            "curl",
            "-sS",
            "-c",
            jar,
            "-b",
            jar,
            "-X",
            "POST",
            f"{HOMARR_URL}/api/auth/callback/credentials",
            "-H",
            "Content-Type: application/x-www-form-urlencoded",
            "--data-urlencode",
            f"csrfToken={csrf}",
            "--data-urlencode",
            f"name={os.environ['HOMARR_ADMIN_USER']}",
            "--data-urlencode",
            f"password={os.environ['HOMARR_ADMIN_PASSWORD']}",
            "--data-urlencode",
            f"callbackUrl={HOMARR_URL}/",
        ],
        check=True,
        capture_output=True,
    )
    created = trpc_via_cookie(jar, "apiKeys.create", {"name": "stack-automation", "readOnly": False})
    return created["apiKey"]


def ensure_api_key() -> str:
    key = os.environ.get("HOMARR_API_KEY", "").strip()
    if key:
        return key
    key = login_session()
    env_path = ROOT / ".env"
    line = f"HOMARR_API_KEY={key}\n"
    if env_path.is_file():
        text = env_path.read_text()
        if re.search(r"^HOMARR_API_KEY=", text, re.M):
            text = re.sub(r"^HOMARR_API_KEY=.*$", line.strip(), text, flags=re.M)
        else:
            text += "\n" + line
        env_path.write_text(text)
    else:
        env_path.write_text(line)
    os.environ["HOMARR_API_KEY"] = key
    print(f"Wrote HOMARR_API_KEY to {env_path} (gitignored)", file=sys.stderr)
    return key


def arr_xml_key(path: Path) -> str:
    m = re.search(r"<ApiKey>([^<]+)</ApiKey>", path.read_text())
    if not m:
        raise RuntimeError(f"No ApiKey in {path}")
    return m.group(1)


def bazarr_key(path: Path) -> str:
    for line in path.read_text().splitlines():
        if line.strip().startswith("apikey:"):
            return line.split(":", 1)[1].strip()
    raise RuntimeError(f"No apikey in {path}")


def jellyfin_key(db_path: Path) -> str:
    import sqlite3

    con = sqlite3.connect(db_path)
    row = con.execute("SELECT AccessToken FROM ApiKeys LIMIT 1").fetchone()
    con.close()
    if not row:
        raise RuntimeError(f"No Jellyfin API key in {db_path}")
    return row[0]


def seerr_key(path: Path) -> str:
    data = json.loads(path.read_text())
    key = data.get("apiKey") or (data.get("main") or {}).get("apiKey", "")
    if not key:
        raise RuntimeError(f"No apiKey in {path}")
    return key


def read_keys() -> dict[str, str]:
    root = Path(os.environ.get("ARR_CONFIG_ROOT", Path.home() / "arr/config"))
    jf_db = Path(os.environ.get("JELLYFIN_DB", "/mnt/jellyfin/jellyfin/config/data/jellyfin.db"))
    return {
        "sonarr": arr_xml_key(root / "sonarr/config.xml"),
        "radarr": arr_xml_key(root / "radarr/config.xml"),
        "prowlarr": arr_xml_key(root / "prowlarr/config.xml"),
        "bazarr": bazarr_key(root / "bazarr/config/config.yaml"),
        "jellyfin": jellyfin_key(jf_db),
        "jellyseerr": seerr_key(root / "jellyseerr/settings.json"),
        "qb_user": os.environ["QBIT_USER"],
        "qb_pass": os.environ["QBIT_PASS"],
    }


def homarr_sqlite(sql: str) -> None:
    """Homarr DB is root-owned inside the container; patch via a short-lived Alpine sidecar."""
    appdata = ROOT / "homarr" / "appdata"
    if not (appdata / "db" / "db.sqlite").is_file():
        raise RuntimeError(f"Homarr DB missing at {appdata}/db/db.sqlite")
    esc = sql.replace("'", "'\"'\"'")
    subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "-v",
            f"{appdata}:/data:rw",
            "alpine:3.20",
            "sh",
            "-c",
            f"apk add --no-cache sqlite >/dev/null && sqlite3 /data/db/db.sqlite '{esc}'",
        ],
        check=True,
    )


def integration_ensure_url(api_key: str, name: str, url: str) -> None:
    integrations = trpc(api_key, "integration.all")
    match = next((i for i in integrations if i.get("name") == name), None)
    if not match or (match.get("url") or "").rstrip("/") == url.rstrip("/"):
        return
    try:
        rest(api_key, "PATCH", f"/api/integrations/{match['id']}", {"url": url})
    except RuntimeError:
        homarr_sqlite(f"UPDATE integration SET url = '{url}' WHERE id = '{match['id']}'")
    print(f"Updated integration {name!r} url -> {url}", file=sys.stderr)


def integration_create(api_key: str, name: str, kind: str, url: str, secrets: list[dict]) -> str:
    existing = {i["name"]: i["id"] for i in trpc(api_key, "integration.all")}
    if name in existing:
        integration_ensure_url(api_key, name, url)
        return existing[name]
    res = trpc(
        api_key,
        "integration.create",
        {
            "name": name,
            "url": url,
            "kind": kind,
            "secrets": secrets,
            "attemptSearchEngineCreation": False,
        },
    )
    return res["integration"]["id"]


def prune_removed_apps(api_key: str) -> None:
    try:
        page = rest(api_key, "GET", "/api/apps/paginated?pageIndex=0&pageSize=100&search=")
    except RuntimeError as exc:
        print(f"Note: could not list apps for prune: {exc}", file=sys.stderr)
        return
    for app in page.get("items", []):
        name = (app.get("name") or "").strip()
        href = (app.get("href") or "").strip()
        if name not in REMOVED_APP_NAMES and not any(m in href for m in REMOVED_APP_HREF_MARKERS):
            continue
        app_id = app["id"]
        try:
            rest(api_key, "DELETE", f"/api/apps/{app_id}")
        except RuntimeError:
            esc_id = app_id.replace("'", "''")
            homarr_sqlite(f"DELETE FROM app WHERE id = '{esc_id}'")
        print(f"Removed stale Homarr app {name!r}", file=sys.stderr)


def ensure_app(api_key: str, name: str, href: str, icon: str) -> str:
    page = rest(api_key, "GET", "/api/apps/paginated?pageIndex=0&pageSize=100&search=")
    for app in page.get("items", []):
        if app.get("name") == name:
            return app["id"]
    created = rest(
        api_key,
        "POST",
        "/api/apps",
        {
            "name": name,
            "description": "",
            "href": href,
            "iconUrl": ICON.format(icon=icon),
            "pingUrl": "",
        },
    )
    return created["id"]


def ensure_board(api_key: str) -> str:
    boards = rest(api_key, "GET", "/api/boards")
    for b in boards:
        if b["name"] in (BOARD_NAME, "dashboard"):
            bid = b["id"]
            if b["name"] != BOARD_NAME:
                try:
                    rest(api_key, "PATCH", f"/api/boards/{bid}/name", {"name": BOARD_NAME})
                except RuntimeError:
                    print(f"Note: keep board name {b['name']!r} (rename to {BOARD_NAME!r} rejected)", file=sys.stderr)
            return bid
    raise RuntimeError("No Homarr board found — create one in the UI first")


def patch_system_resources_widget(api_key: str, board_id: str) -> None:
    """Keep systemResources charts meaningful (host WiFi, not container bridge)."""
    board = trpc(api_key, "board.getBoardByName", {"name": BOARD_NAME})
    if board.get("id") != board_id:
        return
    widgets = [i for i in board.get("items", []) if i.get("kind") == "systemResources"]
    if not widgets:
        return
    wrapped = {"json": SYSTEM_RESOURCES_OPTIONS}
    for widget in widgets:
        try:
            rest(
                api_key,
                "PATCH",
                f"/api/boards/{board_id}/items/{widget['id']}/options",
                {"options": SYSTEM_RESOURCES_OPTIONS},
            )
        except RuntimeError:
            opts = json.dumps(wrapped).replace("'", "''")
            homarr_sqlite(f"UPDATE item SET options = '{opts}' WHERE id = '{widget['id']}'")


def add_widget(
    api_key: str,
    board_id: str,
    kind: str,
    width: int,
    height: int,
    *,
    integration_ids: list[str] | None = None,
    app_ids: list[str] | None = None,
    options: dict | None = None,
) -> None:
    body: dict = {
        "boardId": board_id,
        "kind": kind,
        "size": {"width": width, "height": height},
        "options": options or {},
    }
    if integration_ids:
        body["integrationIds"] = integration_ids
    if app_ids:
        body["appIds"] = app_ids
    rest(api_key, "POST", "/api/boards/items", body)


def main() -> int:
    for var in ("HOMARR_ADMIN_USER", "HOMARR_ADMIN_PASSWORD", "QBIT_USER", "QBIT_PASS"):
        if not os.environ.get(var):
            print(f"Set {var} in scripts/.env", file=sys.stderr)
            return 1

    api_key = ensure_api_key()
    keys = read_keys()
    prune_removed_apps(api_key)

    integ: dict[str, str] = {
        "sonarr": integration_create(
            api_key, "Sonarr", "sonarr", "http://sonarr:8989", [{"kind": "apiKey", "value": keys["sonarr"]}]
        ),
        "radarr": integration_create(
            api_key, "Radarr", "radarr", "http://radarr:7878", [{"kind": "apiKey", "value": keys["radarr"]}]
        ),
        "prowlarr": integration_create(
            api_key,
            "Prowlarr",
            "prowlarr",
            "http://prowlarr:9696",
            [{"kind": "apiKey", "value": keys["prowlarr"]}],
        ),
        "bazarr": integration_create(
            api_key, "Bazarr", "bazarr", "http://bazarr:6767", [{"kind": "apiKey", "value": keys["bazarr"]}]
        ),
        "jellyfin": integration_create(
            api_key,
            "Jellyfin",
            "jellyfin",
            "http://host.docker.internal:8096",
            [{"kind": "apiKey", "value": keys["jellyfin"]}],
        ),
        "jellyseerr": integration_create(
            api_key,
            "Seerr",
            "jellyseerr",
            "http://jellyseerr:5055",
            [{"kind": "apiKey", "value": keys["jellyseerr"]}],
        ),
        "qbit": integration_create(
            api_key,
            "qBittorrent",
            "qBittorrent",
            "http://qbittorrent:8080",
            [
                {"kind": "username", "value": keys["qb_user"]},
                {"kind": "password", "value": keys["qb_pass"]},
            ],
        ),
    }

    try:
        urllib.request.urlopen("http://127.0.0.1:61208/api/4/status", timeout=2)
        integ["glances"] = integration_create(api_key, "Glances", "glances", GLANCES_URL, [])
    except OSError:
        print("Note: start glances in compose for host CPU/RAM/network charts", file=sys.stderr)

    lan = LAN_IP
    apps = [ensure_app(api_key, name, href.format(lan=lan), icon) for name, href, icon in APP_SPECS]

    board_id = ensure_board(api_key)
    try:
        rest(api_key, "PATCH", f"/api/boards/{board_id}/home", {})
    except RuntimeError:
        pass

    try:
        patch_system_resources_widget(api_key, board_id)
    except RuntimeError as exc:
        print(f"Note: could not patch systemResources widget: {exc}", file=sys.stderr)

    add_widget(api_key, board_id, "dockerContainers", 12, 5)
    if "glances" in integ:
        add_widget(
            api_key,
            board_id,
            "systemResources",
            8,
            4,
            integration_ids=[integ["glances"]],
            options={"visibleCharts": ["cpu", "memory", "network"]},
        )
    add_widget(
        api_key, board_id, "mediaServer", 6, 4, integration_ids=[integ["jellyfin"]]
    )
    add_widget(api_key, board_id, "downloads", 6, 4, integration_ids=[integ["qbit"]])
    add_widget(
        api_key,
        board_id,
        "calendar",
        6,
        4,
        integration_ids=[integ["sonarr"], integ["radarr"]],
    )
    add_widget(
        api_key,
        board_id,
        "mediaRequests-requestStats",
        4,
        3,
        integration_ids=[integ["jellyseerr"]],
    )
    add_widget(
        api_key, board_id, "bazarr", 4, 3, integration_ids=[integ["bazarr"]]
    )
    add_widget(api_key, board_id, "bookmarks", 12, 3, app_ids=apps)

    print(f"Homarr dashboard ready: {HOMARR_URL} (board: {BOARD_NAME})")
    return 0


if __name__ == "__main__":
    sys.exit(main())