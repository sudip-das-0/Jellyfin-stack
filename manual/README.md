# Manual scripts

Not wired to systemd or `download-maintenance.sh`. Automated map: [docs/automation-manifest.md](../docs/automation-manifest.md).

| Directory | Contents |
|-----------|----------|
| `lg-tv/` | log cleanup, queue prune, requeue from skipped / deadletter |
| `maintenance/` | `retry-failed-downloads.py`, `repair-sidecars-from-torrents.py`, `media-defragment.sh` (`MEDIA_DEFRAG_ALLOW=1`) |
| `jellyfin/` | `jellyfin-db-trim.sh` |
| `apply/` | `bazarr-resync-from-arr.sh`, `apply-qsv-transcode-policy.sh` |
| `host/` | `jf.sh`, `jellyfin-cli.sh`, install/fix helpers |
| `hooks/` | optional NetworkManager qBit profile dispatcher |
| `lib/` | `lg_tv_extents.sh` (defrag + optional `LG_TV_TIGHTEN_EXTENTS=1`) |