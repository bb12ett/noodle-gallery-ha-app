# Noodle Gallery Home Assistant App

This all-in-one app runs **Noodle Gallery** (an Immich fork with Shared Spaces, Global People, pet detection, and native mobile apps) inside Home Assistant OS.

## Storage Architecture

- **Database & Cache (always local NVMe/SSD):**
  - PostgreSQL: `/data/postgres`
  - Redis: `/data/redis`
  - ML model cache: `/data/model-cache`
  - Auto-generated DB password: `/data/.secrets.env`
- **Media Library (configurable):**
  - Set `media_location` to any path under `/media/...` or `/share/...` (for example, `/media/noodle-gallery` or an HAOS-mounted NAS share like `/media/root/noodle-gallery`).
  - **Never** point PostgreSQL at an SMB/NFS share — this app keeps them safely separated automatically.

## Testing Side-by-Side with Nextcloud Memories

1. Mount your NAS share in Home Assistant (**Settings → System → Storage**) or use `external_storage_mounts` below.
2. Point `media_location` at a new empty folder on your NAS (e.g. `/media/root/noodle-gallery`).
3. Inside Noodle Gallery's web UI (**Administration → External Libraries**), add your existing Nextcloud photo directory (e.g. `/media/root/nextcloud/data/<user>/files/Photos`) as a **read-only** External Library.
4. Scan to preview your library with Shared Spaces, Global People, and AI search — without moving or modifying any Nextcloud files.

## Configuration Options

| Option | Default | Description |
| :--- | :--- | :--- |
| `media_location` | `/media/noodle-gallery` | Path where Noodle Gallery stores uploaded photos & thumbnails (`/media/...` or `/share/...`). |
| `enable_ml` | `true` | Enable built-in machine learning (face recognition, pet detection, CLIP search). |
| `ml_workers` | `1` | Number of ML worker processes. |
| `ml_model_ttl` | `300` | Seconds before unloading idle ML models from RAM. |
| `db_storage_type` | `SSD` | Hint for PostgreSQL tuning (`SSD` or `HDD`). |
| `log_level` | `log` | `verbose`, `debug`, `log`, `warn`, or `error`. |
| `trusted_proxies` | `172.30.32.0/23` | CIDR ranges trusted for reverse proxy headers (e.g. NGINX SSL proxy). |
| `tz` | `UTC` | IANA timezone identifier (e.g. `UTC`, `Europe/London`, `America/New_York`). |
| `external_storage_mounts` | `[]` | Optional CIFS/SMB or NFS shares mounted under `/mnt/<name>`. |
| `env_vars` | `[]` | Extra key/value environment variables passed to Noodle Gallery. |
