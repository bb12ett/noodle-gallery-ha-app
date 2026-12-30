# Noodle Memories Home Assistant App

This companion app wraps [`sam-dumont/immich-memories`](https://github.com/sam-dumont/immich-memories) to turn your **Noodle Gallery** (or Immich) photos and videos into automated highlight-reel memory films.

## Storage Architecture

- **App State & Caches (always local NVMe/SSD):**
  - SQLite database, settings & state: `/data/immich-memories`
  - Model cache: `/data/immich-memories/models/huggingface`
  - Auto-generated secrets & admin password: `/data/.secrets.json`
- **Films & Music (configurable):**
  - `output_location`: where rendered `.mp4` memory films are saved (default `/media/noodle-memories`).
  - `music_folder`: optional custom music library organized into mood subfolders under `/media/...` or `/share/...` (default `/media/memories-music`). Films fall back to the bundled music library when a mood folder is empty.

## Quick Start

1. In Noodle Gallery, create an **API Key** (**Account Settings → API Keys**).
2. In Home Assistant (**Settings → Apps → Noodle Memories → Configuration**):
   - Set `noodle_url` to your Noodle Gallery LAN URL (e.g. `http://192.168.1.50:2283` — do **not** use `localhost`).
   - Paste your API key into `api_key`.
   - Adjust `output_location`, `music_folder`, and `output_album_name` if desired.
3. Click **Start** and check the **Log** tab for the auto-generated admin password (only generated if `auth_password` is left blank).
4. Open `http://<your-ha-ip>:22830`, sign in, download any needed models in the UI, and render your first highlight reel!

## Configuration Options

| Option | Default | Description |
| :--- | :--- | :--- |
| `noodle_url` | `""` | Base URL of your Noodle Gallery / Immich server (e.g. `http://192.168.1.50:2283`). |
| `api_key` | `""` | Noodle Gallery / Immich API key. |
| `schedule_enabled` | `false` | Enable the built-in daily automatic memory-detection and render run. |
| `schedule_daily_at` | `"09:00"` | Local wall-clock time (`HH:MM`, 24-hour) for the daily automated run. |
| `upload_to_immich` | `false` | Automatically upload finished automated films back into Noodle Gallery. |
| `output_album_name` | `"Memories"` | Album name used when uploading finished films back to Noodle Gallery. |
| `output_location` | `/media/noodle-memories` | Directory under `/media` or `/share` where rendered films are saved. |
| `music_folder` | `/media/memories-music` | Optional directory under `/media` or `/share` containing mood subfolders of your own music. |
| `auth_username` | `admin` | Web UI sign-in username. |
| `auth_password` | `""` | Web UI password. If empty, a persistent password is generated in `/data/.secrets.json` and logged on first boot. |
| `tz` | `UTC` | IANA timezone identifier (e.g. `UTC`, `Europe/London`, `America/New_York`). |
| `env_vars` | `[]` | Extra `IMMICH_MEMORIES_*` key/value environment variables. |

## Notes

- **Network port:** The container listens on `8080`, mapped to host port **`22830`** by default.
- **Permissions:** The upstream container runs as UID/GID `1000` (`immich`). This app automatically handles ownership for `/data/immich-memories` and creates `output_location` before dropping privileges. If `output_location` is on an SMB/NFS share, ensure the share allows writes from the mount's configured user.
