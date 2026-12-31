# Noodle Gallery — Home Assistant Apps

[![Open your Home Assistant instance and show the add app repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fbb12ett%2Fnoodle-gallery-ha-app)

One Home Assistant App Store repository providing two self-contained apps:

| App | Upstream | Port | Purpose |
| :--- | :--- | :---: | :--- |
| **`noodle-gallery`** | [`open-noodle/gallery`](https://github.com/open-noodle/gallery) | `2283` | All-in-one photo & video server + ML + PostgreSQL (+ pgvector/VectorChord) + Redis |
| **`noodle-reels`** | Built-in | *(headless)* | Install-and-forget highlight reel generator with optional vision-LLM curation & Intel QSV FFmpeg rendering |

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
4. Install **Noodle Gallery** (and optionally **Noodle Reels**).
5. Configure your options and click **Start**.
6. Open Noodle Gallery on `http://<your-ha-ip>:2283`. *(Noodle Reels runs headlessly in the background and uploads finished reels straight into your `Memories` album!)*

## Features

### Noodle Gallery (`noodle-gallery/`)
- **1-App Install:** Bundles `gallery-server`, `gallery-ml` (optional toggle), Redis, and PostgreSQL with pgvector/VectorChord.
- **Safe Storage Split:** PostgreSQL (`/data/postgres`), Redis (`/data/redis`), and ML cache (`/data/model-cache`) always stay on local HAOS NVMe; uploaded media lives wherever `media_location` points (e.g. `/media/noodle-gallery`).
- **Optional External SMB/NFS Mounts:** Mount NAS shares under `/mnt/<name>` if not already mounted via HAOS Storage.
- **Auto-generated Secrets:** Generates a persistent PostgreSQL password on first boot inside `/data/.secrets.env` (never hardcoded).
- **Backup-Friendly:** Uses Home Assistant's native cold backup (`backup: cold`) with regenerable caches and logs excluded.

### Noodle Reels (`noodle-reels/`)
- **Install & Forget:** Runs silently on a daily schedule (plus `run_on_start` for testing) — no Web UI, no auth passwords, no model downloads.
- **Smart Vision-LLM Curation (Optional):** Connects to any OpenAI-compatible vision API (`gemini-2.5-flash`, `gpt-4o-mini`, `qwen2.5vl`, etc.) to filter out utility clutter (hire car inspections, receipts, tickets, screenshots, blurry shots) while keeping normal family pool, beach, and swimwear photos.
- **Proportional Length & Full Day Coverage:** Picks `target_ratio` (default `0.25`, clamped `min_items`–`max_items`, so a 200-photo trip yields ~50 highlights) evenly distributed across every day of the trip.
- **Hardware-Accelerated FFmpeg:** Auto-detects **Intel QSV** / **VAAPI** with `libx264` fallback. Renders crisp 1080p 30fps MP4s with a title card, blurred pillarbox for vertical media, gentle Ken Burns zoom, short video clips, and optional background music from `music_folder`.
- **Direct Upload:** Saves MP4s under `/media/noodle-reels` and uploads them straight back into your `Memories` album in Noodle Gallery.

## Why Ingress Isn't Enabled

**Noodle Gallery** exposes direct port `2283` instead of Home Assistant Ingress:

1. **Root-path web apps & APIs:** Immich / Noodle Gallery and its native iOS/Android mobile apps expect to talk to the server at `/` (not behind HA's dynamic `/api/hassio_ingress/<token>/` prefix).
2. **Large uploads & streaming:** Video uploads and live streaming perform far more reliably on a direct port or dedicated reverse proxy (e.g. NGINX SSL proxy with `trusted_proxies`).
3. **External access:** Keeping direct ports makes it easy to put it behind your existing reverse proxy or WireGuard VPN while keeping HA's own UI separate.

*(Noodle Reels has no web UI at all — it runs headlessly and uploads straight to Noodle Gallery.)*

## Backups & Storage

- **Local NVMe DB vs. NAS Media:**
  - **PostgreSQL, Redis & app state** live inside each app's `/data` volume on HAOS's local SSD/NVMe. Never move database files onto SMB/NFS — file-locking quirks cause silent corruption.
  - **Photos, thumbnails, custom music & rendered reels** live on `/media/...` or `/share/...` (which can be a HAOS network storage mount on your NAS).
- **Home Assistant Backups:**
  - Both apps use `backup: cold`, so HA cleanly stops the app, snapshots `/data` (including PostgreSQL, Redis AOF, `.secrets.env`, and `/data/state.json`), and restarts it.
  - Large regenerable folders (`cache`, `model-cache`, `logs`, `tmp`) are excluded via `backup_exclude` so backups stay small.
  - HA backups do **not** include external NAS shares mounted under `/media` or `/mnt/*` — back up your photo library separately on your NAS.
- **Updating safely:**
  - A daily GitHub Action checks `open-noodle/gallery` for new releases and opens a PR bumping `build.yaml` and `config.yaml`.
  - Before merging a Noodle Gallery PR, skim the release notes for **PostgreSQL or VectorChord major version bumps**. Once merged, Home Assistant shows a normal **Update** button with automatic backup.

## Troubleshooting

- **App fails to start after updating `external_storage_mounts`:** Verify the share URL, credentials, and that `target` matches `/mnt/<single-folder-name>`. If you already mounted the share in **Settings → System → Storage**, leave `external_storage_mounts` empty and point `media_location` to `/media/<share-name>/...` instead.
- **High RAM usage in Noodle Gallery:** Lower `ml_workers` to `1`, reduce `ml_model_ttl` (e.g. `120` seconds so idle models unload), or set `enable_ml: false` on low-RAM hardware.
- **Database won't start after a manual change:** Check the app logs (`Settings → Apps → Noodle Gallery → Log`) and ensure `/data/postgres` is intact and owned by `postgres:postgres`. Never delete `/data/.secrets.env` unless you are also wiping `/data/postgres`.
- **Noodle Reels can't reach Noodle Gallery:** Use your HA host's LAN IP (e.g. `http://192.168.1.50:2283`) rather than `localhost`, because each HA app runs in its own container.

## Project Structure

```text
noodle-gallery-ha-app/
├── repository.yaml                    # Home Assistant App Store metadata
├── .github/workflows/
│   ├── build.yaml                     # Multi-arch (amd64/aarch64) GHCR builds for both apps
│   └── update-noodle.yaml             # Daily PR auto-bump for open-noodle/gallery
├── noodle-gallery/
│   ├── config.yaml                    # App manifest, options schema, mounts, ports
│   ├── build.yaml                     # Pinned upstream version & DB build args
│   ├── Dockerfile                     # All-in-one server + ML + PG + Redis build
│   ├── DOCS.md                        # In-HA documentation tab
│   ├── icon.png / logo.png            # Official Noodle Gallery artwork
│   ├── translations/en.yaml           # Friendly UI labels
│   └── rootfs/usr/local/bin/
│       └── entrypoint.sh              # Startup & graceful shutdown orchestrator
└── noodle-reels/
    ├── config.yaml                    # Headless highlight-reel manifest & options schema
    ├── build.yaml                     # Base image build args
    ├── Dockerfile                     # Python 3.12 + FFmpeg + Intel QSV/VAAPI
    ├── DOCS.md                        # In-HA documentation tab
    ├── icon.png / logo.png            # App icon & logo
    ├── translations/en.yaml           # Friendly UI labels
    └── rootfs/usr/local/bin/
        ├── entrypoint.py              # Daily scheduler & run_on_start runner
        └── noodle_reels.py            # API client, LLM curator, FFmpeg renderer & uploader
```

## Affiliation & License

- **Unofficial community repository:** This repo is an independent Home Assistant packaging of [Noodle Gallery](https://github.com/open-noodle/gallery) and is not officially affiliated with or endorsed by the `open-noodle` project.
- **Upstream license:** Noodle Gallery (`open-noodle/gallery`) is licensed under **AGPL-3.0**. These apps pull unmodified upstream container images (`ghcr.io/open-noodle/gallery-server` and `ghcr.io/open-noodle/gallery-ml`). Brand artwork (`noodle-gallery/icon.png` and `logo.png`) belongs to `open-noodle/gallery`.
- **This repository:** Home Assistant wrapper manifests, workflows, scripts, and `noodle-reels` are licensed under **MIT**.
