"""Load gitignored stack/.env into os.environ and apply secrets to runtime configs."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path


def load_stack_env_file(path: Path, *, override: bool = False) -> bool:
    if not path.is_file():
        return False
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip()
        if not key:
            continue
        if (val.startswith('"') and val.endswith('"')) or (
            val.startswith("'") and val.endswith("'")
        ):
            val = val[1:-1]
        if not override and key in os.environ:
            continue
        os.environ[key] = val
    return True


def opensubtitles_from_env() -> tuple[str, str, str]:
    return (
        os.environ.get("OPENSUBTITLES_USERNAME", "").strip(),
        os.environ.get("OPENSUBTITLES_PASSWORD", "").strip(),
        os.environ.get("OPENSUBTITLES_API_KEY", "").strip(),
    )


def _yaml_scalar(value: str) -> str:
    if re.search(r"[:#@\s'\"\\]", value) or value in ("", "true", "false", "null"):
        return "'" + value.replace("'", "''") + "'"
    return value


def _opensubtitles_block_flags(text: str) -> tuple[bool, bool, bool]:
    include_ai = include_machine = use_hash = None
    in_block = False
    for line in text.splitlines():
        if line.startswith("opensubtitlescom:"):
            in_block = True
            continue
        if in_block and line and not line.startswith(" "):
            break
        if not in_block or ":" not in line:
            continue
        key, val = (p.strip() for p in line.split(":", 1))
        low = val.lower()
        if key == "include_ai_translated":
            include_ai = low == "true"
        elif key == "include_machine_translated":
            include_machine = low == "true"
        elif key == "use_hash":
            use_hash = low == "true"
    return (
        True if include_ai is None else include_ai,
        True if include_machine is None else include_machine,
        True if use_hash is None else use_hash,
    )


def sync_opensubtitles_to_bazarr_config(cfg_path: Path) -> bool:
    """Replace the whole opensubtitlescom block (avoids duplicate keys from patch updates)."""
    user, password, api_key = opensubtitles_from_env()
    if not (user and password):
        return False
    text = cfg_path.read_text(encoding="utf-8")
    include_ai, include_machine, use_hash = _opensubtitles_block_flags(text)
    text = re.sub(r"^opensubtitlescom:\n(?:  .+\n)+", "", text, count=1, flags=re.M)
    block = (
        "opensubtitlescom:\n"
        f"  include_ai_translated: {'true' if include_ai else 'false'}\n"
        f"  include_machine_translated: {'true' if include_machine else 'false'}\n"
        f"  username: {_yaml_scalar(user)}\n"
        f"  password: {_yaml_scalar(password)}\n"
        f"  use_hash: {'true' if use_hash else 'false'}\n"
    )
    if api_key:
        block += f"  api_key: {_yaml_scalar(api_key)}\n"
    anchor = "pipocas:"
    if anchor not in text:
        return False
    text = text.replace(anchor, block + anchor, 1)
    cfg_path.write_text(text, encoding="utf-8")
    return True


def opensubtitles_api_key_fallback(cfg_path: Path | None = None) -> str:
    _, _, key = opensubtitles_from_env()
    if key:
        return key
    if cfg_path and cfg_path.is_file():
        in_block = False
        for line in cfg_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("opensubtitlescom:"):
                in_block = True
                continue
            if in_block and line and not line.startswith(" "):
                break
            if in_block and line.strip().startswith("api_key:"):
                return line.split(":", 1)[1].strip().strip("'\"")
    try:
        proc = subprocess.run(
            [
                "docker",
                "exec",
                "bazarr",
                "sed",
                "-n",
                "/opensubtitlescom/,/^[a-z]/p",
                "/app/bazarr/bin/bazarr/app/get_providers.py",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        m = re.search(r"'api_key': '([^']+)'", proc.stdout or "")
        if m:
            return m.group(1)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ""