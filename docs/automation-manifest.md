# Automation manifest

Single map of **what runs automatically** vs **manual/archive**. Live repo: `/mnt/jellyfin/scripts`.

## User systemd

| Unit | Schedule / mode | Entry script |
|------|-----------------|--------------|
| `media-stack.service` | optional boot | `docker compose up -d` — **disabled by default**; use **`jf start`** instead |
| `jellyfin-drive-guard.timer` | periodic | `host/jellyfin-drive-guard.sh` → may call `host/recover-jellyfin-drive.sh` |
| `torrent-stall-recovery.timer` | 30 min | `download-maintenance.sh` |
| `queue-missing-downloads.timer` | 24 h | `maintenance/queue-missing-downloads.py` |
| `torrent-library-dedupe.timer` | 24 h | `maintenance/cleanup-torrent-library-orphans.py` |
| `download-activity-log.timer` | 15 min | `maintenance/download-activity-log.sh` |
| `qbit-network-profile.timer` | 2 min | `apply/apply-qbit-network-profile.py` |
| `lg-tv-optimize.service` | always on | `lg-tv/lg-tv-optimize-daemon.sh` |
| `lg-tv-new-media-watch.service` | always on | `lg-tv/lg-tv-watch-new-media.sh` |
| `jellyfin-delete-webhook.service` | always on | `jellyfin/jellyfin-delete-webhook.py` |

## `download-maintenance.sh` chain (every 30 min)

| Step | Script |
|------|--------|
| Log hygiene | `maintenance/prune-stall-logs.py` |
| Jellyfin DB guard | `jellyfin/jellyfin-delete-guard.py` (sanitize / ghosts / empty seasons) |
| Deletes sync | `maintenance/sync-manual-deletes.py` |
| Unmonitor drain | `maintenance/unmonitor-on-import.py --drain-queue` |
| Queue dedupe | `maintenance/queue-dedupe.py` |
| Stall recovery | `maintenance/torrent-stall-recovery.py` |
| Sonarr command queue | `maintenance/sonarr-prune-command-queue.py` |
| Host `temp/*-download-policy.py` | optional |
| Reconcile imports | `maintenance/reconcile-torrents-library.py` |
| qBit hygiene | `maintenance/cleanup-qbit-missing.py`, `cleanup-qbit-completed.py` |
| Partial series | `maintenance/cleanup-partial-series.py` |
| LG top-up | `lg-tv/lg-tv-topup-queue.sh` → `lg-tv-queue-unoptimized.sh` |
| Episode images | `jellyfin/jellyfin-refresh-episode-images.py`, `jellyfin-process-episode-image-refresh.sh` |
| Movie subs queue | `maintenance/process-movie-subtitle-queue.sh` → `download-movie-subs-yify.py` |
| LAPSE corrupt sidecars | `maintenance/repair-lapse-corrupt-sidecars.py` (--limit 25; restore or delete bad `.eng.srt`, prune `.bad-lapse-*`/corrupt `.bak`) |
| Reseed sidecars (no backup) | `maintenance/process-reseed-english-sidecar.py` → subf2m/YIFY/subliminal + LAPSE |
| LAPSE queue | `maintenance/process-lapse-sync-queue.sh` |
| Season completeness | `maintenance/series-season-completeness.py` (+ optional sonarr search helpers) |

## LG TV optimize chain

| Script | Trigger |
|--------|---------|
| `hooks/lg-tv-queue-path.sh` | Sonarr/Radarr import hook |
| `lg-tv/lg-tv-watch-new-media.sh` | inotify on media tree |
| `lg-tv/lg-tv-topup-queue.sh` | maintenance (empty queue) |
| `lg-tv/lg-tv-optimize-daemon.sh` | systemd |
| `lg-tv/lg-tv-process-queue.sh` | daemon |
| `lg-tv/lg-tv-optimize-media.sh` | process-queue |
| `lg-tv/lg-tv-normalize-queue.sh` | register / queue-unoptimized |
| `lg-tv/lg-tv-purge-queue-path.sh` | optimize success / hooks |

## Sonarr / Radarr hooks (`hooks/` → `/data/scripts`)

| Hook script | Event |
|-------------|-------|
| `arr-import-postprocess.sh` | Import |
| `import-sidecar-subs.sh` | (called from import) |
| `lg-tv-queue-path.sh` | (called from import) |
| `arr-on-media-deleted.sh` | Delete |
| `arr-unmonitor-on-import.sh` | Import |

## One-shot setup / re-wire

| Script | When |
|--------|------|
| `setup-new-host.sh` | New PC |
| `register-stack-hooks.sh` | After stack reset |
| `stack-verify.sh` | Health check |

`register-stack-hooks.sh` calls policy scripts under `apply/` (see [`apply/README.md`](../apply/README.md)), `lib/register_*.py`, and `lg-tv-normalize-queue.sh`.

### Operator credentials (`.env` only — never commit)

| Script | `.env` keys |
|--------|-------------|
| `apply/apply-homarr-admin.sh` | `HOMARR_ADMIN_*`, `HOMARR_SECRET_ENCRYPTION_KEY` (compose) |
| `apply/apply-homarr-dashboard.sh` | `HOMARR_API_KEY` (optional), `HOMARR_LAN_IP` |
| `apply/apply-secrets-from-env.sh` | `OPENSUBTITLES_*`, `QBIT_*` (scripts) |

## Manual only (`manual/`)

See [manual/README.md](../manual/README.md): LG queue tools, ext4 defrag, retry blocklist, sidecar repair, DB trim, Bazarr resync, QSV policy, host setup helpers.

## Archive (`archive/deprecated/`)

Scripts not used by automation. See [archive/deprecated/README.md](../archive/deprecated/README.md).

## Shared libraries (`lib/`)

Imported by maintenance Python and bash via `stack-paths.sh` / `PYTHONPATH`. Path constants (`MANUAL_DIR`, `MANUAL_MAINT_DIR`, …) are defined in both `lib/stack-paths.sh` and `lib/arr_common.py`.