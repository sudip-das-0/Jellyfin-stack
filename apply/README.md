# apply/ — one-shot stack policy and operator credentials

Loads secrets from gitignored **`/mnt/jellyfin/scripts/.env`** (template: `.env.example`). Run from repo root after `source lib/stack-paths.sh` or via **`register-stack-hooks.sh`**.

| Script | Purpose |
|--------|---------|
| `apply-homarr-admin.sh` | Homarr admin user from `HOMARR_ADMIN_*` (first install or password sync) |
| `apply-homarr-dashboard.sh` | Apps, *arr integrations, Docker CPU/RAM widget, calendars (`HOMARR_API_KEY` optional) |
| `apply-secrets-from-env.sh` | Bazarr/Jellyfin OpenSubtitles + related secrets |
| `apply-no-seed-download-policy.py` | Sonarr/Radarr/qBit no-seed policy |
| `apply-qbit-network-profile.py` | qBit bind/interface profile |
| `apply-media-language-policy.sh` | Bazarr language policy |
| `apply-lapse-plugin.py` | Jellyfin LAPSE plugin |
| `apply-jellyfin-opensubtitles.sh` | Jellyfin OpenSubtitles plugin |
| `apply-jellyfin-ui-delete-sync.sh` | Jellyfin delete webhook wiring |
| `apply-tv-series-playback.sh` | Sonarr/Jellyfin TV playback prefs |
| `apply-english-audio-preference.py` | Jellyfin English audio default |
| `apply-bazarr-subtitle-defaults.sh` | Bazarr subtitle defaults |
| `bazarr-apply-opensubtitles-apikey.sh` | Bazarr OpenSubtitles API key |

**New host:** `setup-new-host.sh` → copy `.env` → `register-stack-hooks.sh` (runs most apply scripts).