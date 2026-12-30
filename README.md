# Noodle Gallery — Home Assistant Apps

[![Open your Home Assistant instance and show the add app repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fbb12ett%2Fnoodle-gallery-ha-app)

One Home Assistant App Store repository providing two self-contained apps:

| App | Upstream | Port | Purpose |
| :--- | :--- | :---: | :--- |
| **`noodle-gallery`** | [`open-noodle/gallery`](https://github.com/open-noodle/gallery) | `2283` | All-in-one photo & video server + ML + PostgreSQL (+ pgvector/VectorChord) + Redis |
| **`noodle-memories`** | [`sam-dumont/immich-memories`](https://github.com/sam-dumont/immich-memories) | `22830` | Companion app that turns your Noodle Gallery / Immich library into highlight-reel films |

> **Why all-in-one?**
> No separate PostgreSQL or Redis apps to install, wire up, or back up. Everything runs inside Supervisor-managed apps — **with strict storage separation**:
>
> - **Databases, caches & secrets → Local NVMe (`/data/...`)** — safe, fast, and never placed on a network share.
> - **Media libraries, music & rendered films → `/media/...` or `/share/...` (or NAS SMB/NFS mount)** — keep terabytes of media on your NAS while databases stay local.

## Installation

1. In Home Assistant, go to **Settings → Apps → App Store** (or **Settings → Add-ons → Add-on Store**).
2. Click the **⋮** menu (top right) → **Repositories**.
3. Add this repository URL:
   ```text
   https://github.com/bb12ett/noodle-gallery-ha-app
   ```
4. Install **Noodle Gallery** (and optionally **Noodle Memories**).
5. Configure your storage options (`media_location` / `noodle_url` + `api_key`) and click **Start**.
6. Open the web UIs:
   - Noodle Gallery: `http://<your-ha-ip>:2283`
   - Noodle Memories: `http://<your-ha-ip>:22830`

## Features

### Noodle Gallery (`noodle-gallery/`)
- **1-App Install:** Bundles `gallery-server`, `gallery-ml` (optional toggle), Redis, and PostgreSQL with pgvector/VectorChord.
- **Safe Storage Split:** PostgreSQL (`/data/postgres`), Redis (`/data/redis`), and ML cache (`/data/model-cache`) always stay on local HAOS NVMe; uploaded media lives wherever `media_location` points (e.g. `/media/noodle-gallery`).
- **Optional External SMB/NFS Mounts:** Mount NAS shares under `/mnt/<name>` if not already mounted via HAOS Storage.
- **Auto-generated Secrets:** Generates a persistent PostgreSQL password on first boot inside `/data/.secrets.env` (never hardcoded).
- **Backup-Friendly:** Uses Home Assistant's native cold backup (`backup: cold`) with regenerable caches and logs excluded.

### Noodle Memories (`noodle-memories/`)
- **Companion Highlight Reels:** Wraps `ghcr.io/sam-dumont/immich-memories` to automatically detect trips, months, holidays, and albums and render memory films.
- **Clean HA Options:** Configure `noodle_url`, `api_key`, daily schedule (`schedule_enabled` / `schedule_daily_at`), `output_album_name`, `upload_to_immich`, `output_location`, and `music_folder` under `/media` or `/share`.
- **Local State, NAS Output:** SQLite DB, settings, and model cache stay in `/data/immich-memories`; rendered films and custom music stay on `/media` or `/share`.
- **Auto-generated Admin Login:** If `auth_password` is left blank, a persistent password is generated in `/data/.secrets.json` and printed once to the app logs on first start.

## Why Ingress Isn't Enabled

Both apps expose direct TCP ports (`2283` and `22830`) instead of Home Assistant Ingress:

1. **Root-path web apps & APIs:** Immich / Noodle Gallery and its native iOS/Android mobile apps expect to talk to the server at `/` (not behind HA's dynamic `/api/hassio_ingress/<token>/` prefix).
2. **Large uploads & streaming:** Video uploads, live streaming, and NiceGUI WebSockets perform far more reliably on a direct port or dedicated reverse proxy (e.g. NGINX SSL proxy with `trusted_proxies`).
3. **External access:** Keeping direct ports makes it easy to put them behind your existing reverse proxy or WireGuard VPN while keeping HA's own UI separate.

## Backups & Storage

- **Local NVMe DB vs. NAS Media:**
  - **PostgreSQL, Redis & SQLite** live inside each app's `/data` volume on HAOS's local SSD/NVMe. Never move database files onto SMB/NFS — file-locking quirks cause silent corruption.
  - **Photos, thumbnails, custom music & rendered videos** live on `/media/...` or `/share/...` (which can be a HAOS network storage mount on your NAS).
- **Home Assistant Backups:**
  - Both apps use `backup: cold`, so HA cleanly stops the app, snapshots `/data` (including PostgreSQL, Redis AOF, `.secrets.env` / `.secrets.json`, and settings), and restarts it.
  - Large regenerable folders (`cache`, `model-cache`, `logs`) are excluded via `backup_exclude` so backups stay small.
  - HA backups do **not** include external NAS shares mounted under `/media` or `/mnt/*` — back up your photo library separately on your NAS.
- **Updating safely:**
  - A daily GitHub Action checks both `open-noodle/gallery` and `sam-dumont/immich-memories` for new releases and opens a PR bumping `build.yaml` and `config.yaml`.
  - Before merging a Noodle Gallery PR, skim the release notes for **PostgreSQL or VectorChord major version bumps**. Once merged, Home Assistant shows a normal **Update** button with automatic backup.

## Troubleshooting

- **App fails to start after updating `external_storage_mounts`:** Verify the share URL, credentials, and that `target` matches `/mnt/<single-folder-name>`. If you already mounted the share in **Settings → System → Storage**, leave `external_storage_mounts` empty and point `media_location` to `/media/<share-name>/...` instead.
- **High RAM usage in Noodle Gallery:** Lower `ml_workers` to `1`, reduce `ml_model_ttl` (e.g. `120` seconds so idle models unload), or set `enable_ml: false` on low-RAM hardware.
- **Database won't start after a manual change:** Check the app logs (`Settings → Apps → Noodle Gallery → Log`) and ensure `/data/postgres` is intact and owned by `postgres:postgres`. Never delete `/data/.secrets.env` unless you are also wiping `/data/postgres`.
- **Noodle Memories login password:** If you left `auth_password` empty, check the app's first-boot log for the generated password (stored persistently in `/data/.secrets.json`). To reset it, set `auth_password` in the app Configuration tab and restart.
- **Noodle Memories can't reach Noodle Gallery:** Use your HA host's LAN IP (e.g. `http://192.168.1.50:2283`) rather than `localhost`, because each HA app runs in its own container.

## Project Structure

```text
noodle-gallery-ha-app/
├── repository.yaml                    # Home Assistant App Store metadata
├── .github/workflows/
│   ├── build.yaml                     # Multi-arch (amd64/aarch64) GHCR builds for both apps
│   └── update-noodle.yaml             # Daily PR auto-bump for both upstream repos
├── noodle-gallery/
│   ├── config.yaml                    # App manifest, options schema, mounts, ports
│   ├── build.yaml                     # Pinned upstream version & DB build args
│   ├── Dockerfile                     # All-in-one server + ML + PG + Redis build
│   ├── DOCS.md                        # In-HA documentation tab
│   ├── translations/en.yaml           # Friendly UI labels
│   └── rootfs/usr/local/bin/
│       └── entrypoint.sh              # Startup & graceful shutdown orchestrator
└── noodle-memories/
    ├── config.yaml                    # Companion app manifest & options schema
    ├── build.yaml                     # Pinned immich-memories version
    ├── Dockerfile                     # Thin wrapper over ghcr.io/sam-dumont/immich-memories
    ├── DOCS.md                        # In-HA documentation tab
    ├── translations/en.yaml           # Friendly UI labels
    └── rootfs/usr/local/bin/
        └── entrypoint.py              # HA options → env vars, secrets & privilege drop
```

## License

MIT
