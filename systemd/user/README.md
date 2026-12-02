# systemd user units (templates)

Units only reference **automated** paths under the repo root (`download-maintenance.sh`, `lg-tv/`, `host/`, …). Manual tools live in [`manual/`](../../manual/README.md). See [`docs/automation-manifest.md`](../../docs/automation-manifest.md).

Install or refresh after editing:

```bash
mkdir -p ~/.config/systemd/user
cp /mnt/jellyfin/scripts/systemd/user/*.service /mnt/jellyfin/scripts/systemd/user/*.timer ~/.config/systemd/user/
systemctl --user daemon-reload
# Stack start: use `jf start` (media-stack.service is optional boot auto-start, disabled by default)
systemctl --user disable media-stack.service 2>/dev/null || true
systemctl --user enable --now torrent-stall-recovery.timer download-activity-log.timer
# LG TV encode worker (only when LG_TV_OPTIMIZE_ENABLED=1 in scripts/.env):
# systemctl --user enable --now lg-tv-optimize.service lg-tv-new-media-watch.service
```

