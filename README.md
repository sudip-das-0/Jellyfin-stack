# Media stack scripts

Operator scripts for Docker *arr + Jellyfin. Live copy: `/mnt/jellyfin/scripts/`.

Runtime app configs are **not** in git (`~/arr/config/`). Logs: `/mnt/jellyfin/logs/`.

## LAN URLs

Host LAN IP is pinned at **192.168.0.175** (Wi‑Fi profile `Sonai 1`). Point TVs, phones, and browsers here — DHCP may also assign `192.168.0.229`, which is the same machine but is **not** what clients are configured to use.

On this PC, `http://127.0.0.1:<port>` works too.

| Service | URL | Login |
|---------|-----|--------|
| **Homarr** (dashboard + widgets) | http://192.168.0.175:7575 | `HOMARR_ADMIN_*` in `.env` (`apply/apply-homarr-admin.sh`) |
| Jellyfin | http://192.168.0.175:8096 | Jellyfin users (server UI — not in `.env`) |
| Seerr (requests) | http://192.168.0.175:5055 | Sign in with Jellyfin (see setup doc) |
| qBittorrent | http://192.168.0.175:8080 | `QBIT_USER` / `QBIT_PASS` in `.env` |
| Radarr (movies) | http://192.168.0.175:7878 | API key in app Settings |
| Sonarr (TV / anime) | http://192.168.0.175:8989 | API key in app Settings |
| Prowlarr (indexers) | http://192.168.0.175:9696 | API key in app Settings |
| Bazarr (subtitles) | http://192.168.0.175:6767 | API key in app Settings |

**Operator secrets:** copy `.env.example` → `.env` on each host. That file is loaded by `lib/stack-paths.sh`, `docker compose`, and systemd (`EnvironmentFile=`). Do not put live passwords in README or other docs.

**Docker start/stop:** **`jf`** (toggle) or **`jf start`** / **`jf stop`** on the host. Per-service: `docker compose stop|start <service>` in this directory, or Homarr’s Docker widget. Boot auto-start is off by default (`media-stack.service` disabled).

## Layout

| Path | Role |
|------|------|
| `docker-compose.yml` | Jellyfin, Seerr, Sonarr, Radarr, Bazarr, Prowlarr, qBittorrent, Homarr, Glances |
| `lib/` | Shared paths and helpers: `stack-paths.sh` (shell), `arr_common.py` (*arr/qBit/state JSON), `jellyfin_api.py` (Jellyfin REST + API key), `jellyfin_db_lib.py` (sqlite), `arr_notifications.py` |
| `hooks/` | Sonarr/Radarr CustomScripts (mounted as `/data/scripts`); `hook-lib.sh` holds the flock queue helpers (`queue_append_unique`, `queue_drain`, `queue_filter`, …) shared with host scripts |
| `maintenance/` | 30‑min download pipeline (dedupe, stall, import, cleanup) |
| `lg-tv/` | LG WebOS remux/transcode queue on the SSD (automated worker chain) |
| `manual/` | Operator scripts (defrag, retry downloads, Bazarr resync, …) — [manual/README.md](manual/README.md) |
| `archive/` | Archived scripts — [archive/deprecated/README.md](archive/deprecated/README.md) |
| `jellyfin/` | DB delete-guard, episode images, webhook listener |
| `apply/` | One-shot policy + `.env` credentials — [apply/README.md](apply/README.md) |
| `temp/` | Host-only extras (gitignored): show-specific policies, blocked titles |
| `host/` | SSD mount guard / recover; `prune-docker-jellyfin-space.sh` (Docker + Jellyfin cache/logs) |
| `systemd/user/` | User units (copy to `~/.config/systemd/user/`) |
| `docs/` | Setup + download behaviour |

**New PC:** plug in the SSD, then `./setup-new-host.sh` (packages, `/mnt/jellyfin` mount, Docker, systemd). Copy `~/arr/config` from the old machine afterwards.

Start: **`jf`** or **`jf start`** (after the jellyfin SSD is mounted).

Re-wire: `./register-stack-hooks.sh` (includes `apply/*` + Homarr from `.env`) · Verify: `./stack-verify.sh` · Automation: [`docs/automation-manifest.md`](docs/automation-manifest.md) · Apply index: [`apply/README.md`](apply/README.md) · Manual: [`manual/`](manual/)

## After a torrent finishes

1. Sonarr/Radarr **hardlink** the file into `/mnt/jellyfin/media` and **remove** it from qBittorrent (no seeding).
2. Import hook copies matching `.srt` → `{video}.eng.srt` (optional LG optimize queue when `LG_TV_OPTIMIZE_ENABLED=1`).
3. Bazarr searches for English subs if none were in the release.
4. **LAPSE** (Jellyfin plugin) autosyncs sidecar timing on new items; bulk sync from Dashboard → LAPSE.
5. **LG TV library pipeline** (optional): set `LG_TV_OPTIMIZE_ENABLED=1` in `scripts/.env`, enable `lg-tv-optimize.service` + `lg-tv-new-media-watch.service`. All imports (including Blu-ray REMUX) are remuxed/transcoded **in place** under `/mnt/jellyfin/media`. Policy toggles (`LG_TV_MAX_GIB_PER_HOUR`, optional `LG_TV_SKIP_REMUX`, …) live in `.env` — see `.env.example`.
6. Every 30 min, `download-maintenance.sh` dedupes queues, recovers 12h stalls, imports orphans, and syncs deletes.

What rewrites the video (skipping/corruption): [`docs/from-download-to-tv.md`](docs/from-download-to-tv.md)  
Download rules: [`docs/jellyfin-download-behaviour.md`](docs/jellyfin-download-behaviour.md)
