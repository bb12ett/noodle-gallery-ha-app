# Noodle Reels Home Assistant App

An **install-and-forget** companion app for **Noodle Gallery** (and Immich) that automatically turns your albums, months, and years into polished highlight-reel MP4s and uploads them straight back into your library.

No Web UI to babysit, no login passwords, and no local model downloads.

## How It Works

1. **Discovers memories automatically (zero human input):**
   - **Trips & Road Trips** (auto-detected from GPS away from home — e.g. `Salou 2026`, `France Road Trip 2026`).
   - **Holidays & Special Days** (Christmas, New Year, Valentine's Day, Easter, Halloween, Bonfire Night).
   - **Seasons** (`Spring`, `Summer`, `Autumn`, `Winter` once each season ends).
   - **Big Event / Burst Days** (days with 3×+ your normal photo volume — catches birthdays, weddings, parties, concerts).
   - **Albums** (any manual album with at least `min_album_assets` items).
   - **Weekly, Monthly & Yearly** recaps.
   - **People & Together** (individual reels per named person + couple/group reels when people appear together).
   - **Pets** (smart search for dogs/cats/pets).
   - **Best Of Favourites** (yearly favourites-only reel).
   - **Throwbacks** ("On This Week" across previous years).
   - **Smart Themes** (`Beach & Sea`, `Food & Dining`, `Sunsets & Skies`, `Concerts & Nights Out`).
2. **Curates smartly (100% local default + optional Vision LLM):**
   - **Built-in Local Default (no LLM or cloud API required):**
     - Instant 0 ms filename filter removes obvious screenshots, screen recordings, receipts, invoices, boarding passes, and QR/barcode files (never drops favourites).
     - Uses **Noodle Gallery / Immich's existing local CLIP smart search** (`POST /api/search/smart`) to penalize utility clutter (receipts, screenshots, car inspections, tickets/menus, blurry/dark shots) and boost family/scenic highlights. Automatically skips CLIP cleanly if an instance is un-indexed or has ML disabled.
     - Names trips automatically using a **built-in global GPS & regional naming database** (`place_regions.py`) covering UK counties/national parks, European coasts & islands, cruise corridors (e.g. `Canaries & Madeira Cruise`, `Mediterranean Cruise`), Americas, Asia, Africa, and Oceania.
   - **Optional Vision LLM:** If you configure `llm_base_url`, `llm_api_key`, and `llm_model` (any OpenAI-compatible endpoint such as Gemini, OpenAI, or OpenRouter), thumbnails are scored in batches instead — and if the LLM is ever unreachable, it seamlessly falls back to the local CLIP + filename + GPS naming pipeline.
3. **Scales proportionally:**
   - Picks `target_ratio` of each album/period (clamped between `min_items` and `max_items`).
   - Example: a 200-photo holiday at `0.25` ratio picks **50 highlights** evenly spread across every day of the trip — never just 8!
4. **Renders & uploads automatically:**
   - Opens with one of **16 rotating animated title cards** (`globe_zoom` with real home→destination arc, `photo_wall`, `polaroid_stack`, `split_collage`, `spotlight_filmstrip`, `hero_blur`, `ken_burns_duo`, `aperture_iris`, `floating_cards`, `horizon_dawn`, `calendar_flip`, `bokeh_dream`, `postcard_stamp`, `radial_burst`, `kinetic_type`, `curtain_reveal`), matched to the reel type so consecutive reels always look fresh.
   - Renders a crisp 1080p 30fps MP4 with gentle Ken Burns zoom on photos, blurred pillarbox for portrait media (no harsh black bars), short video clips, and optional background music from `music_folder`.
   - Uses **Intel QSV** / **VAAPI** hardware acceleration when available, with automatic `libx264` fallback.
   - Saves a copy under `output_location` and (when `upload_to_gallery: true`) uploads it into your **`Memories`** album with **`archive_uploaded: true`** so it stays **hidden from your main camera roll**.
   - **Auto-expires after `retention_days` (default `30` days)** unless you save a reel manually by **favouriting it (❤️)**, **unarchiving it**, or **adding it to another album** — just like Google Photos!
   - Limits generation to `max_reels_per_run` (default `3`) per daily run so Day 1 never hammers your server.
   - Records finished reels in `/data/state.json` so they aren't re-rendered unnecessarily.

## Quick Setup

1. In Noodle Gallery, create an API key (**Account Settings → API Keys**).
2. In Home Assistant (**Settings → Apps → Noodle Reels → Configuration**):
   - Set `noodle_url` (e.g. `http://192.168.1.50:2283` — do not use `localhost`).
   - Paste `api_key`.
   - Optional: add an OpenAI-compatible vision LLM (`llm_base_url`, `llm_api_key`, `llm_model`) to filter out hire car / receipt / screenshot clutter.
   - Optional: drop MP3/M4A tracks into `music_folder` (`/media/memories-music`).
3. Click **Start**. Turn `run_on_start: true` for your first test run (then switch it back to `false` if you only want the daily `03:00` schedule).

## Configuration Options

| Option | Default | Description |
| :--- | :--- | :--- |
| `noodle_url` | `""` | Base URL of your Noodle Gallery / Immich server. |
| `api_key` | `""` | API key for reading media and uploading finished reels. |
| `output_album_name` | `"Memories"` | Album where finished highlight reels are uploaded (auto-created if missing). |
| `upload_to_gallery` | `true` | Upload rendered reels to Noodle Gallery (set `false` for `/media/noodle-reels` only). |
| `archive_uploaded` | `true` | Archive uploaded reels so they live only in `Memories` and stay off your main timeline. |
| `retention_days` | `0` | Optional: auto-delete unsaved reels after X days (`0` = keep forever). Favourite ❤️, unarchive, or add to another album to protect a reel if enabled. |
| `remake_missing` | `false` | When `true`, clears any trashed/deleted reels from `/data/state.json` so they get remade automatically. |
| `max_reels_per_run` | `3` | Maximum new reels rendered per scheduled pass. |
| `notify_service` | `""` | Optional HA notify service (e.g. `notify.mobile_app_your_phone`) sent when a new reel is ready. |
| `notify_click_url` | `""` | Optional URL opened when tapping the notification (defaults to `noodle_url`). |
| `output_location` | `/media/noodle-reels` | Local/NAS folder where rendered MP4s are saved. |
| `music_folder` | `/media/memories-music` | Optional folder of `.mp3`/`.m4a`/`.opus`/`.flac`/`.wav`/`.ogg` tracks for background music. |
| `schedule_enabled` | `true` | Run automatically once a day at `schedule_time`. |
| `schedule_time` | `"03:00"` | Daily 24-hour run time (`HH:MM`). |
| `run_on_start` | `false` | Run one pass immediately when the app starts (useful for testing). |
| `generate_trips` | `true` | Automatically detect multi-day trips from GPS away from home coordinates. |
| `home_latitude` / `home_longitude` | `0.0` / `0.0` | Your home coordinates (used for trip detection; leave `0.0` to disable). |
| `trip_min_distance_km` | `50` | Minimum distance from home (km) to count as a trip. |
| `trip_min_days` | `2` | Minimum number of days to qualify as a trip. |
| `trip_max_gap_days` | `2` | Maximum day gap before splitting into separate trips. |
| `trip_settle_days` | `5` | Wait this many days after a trip's last away photo before rendering (prevents half-finished reels while on holiday or waiting for Wi-Fi sync). |
| `generate_albums` | `true` | Create reels for albums with `>= min_album_assets` items. |
| `generate_weekly` | `true` | Create a recap reel for the previous calendar week (Mon–Sun). |
| `generate_monthly` | `true` | Create a recap reel for the previous calendar month. |
| `generate_yearly` | `true` | Create a recap reel for the previous calendar year. |
| `generate_holidays` | `true` | Create reels for Christmas, New Year, Easter, Halloween, Valentine's Day & Bonfire Night. |
| `generate_seasons` | `true` | Create reels for Spring, Summer, Autumn & Winter once each ends. |
| `generate_events` | `true` | Auto-detect high-volume burst/event days (birthdays, weddings, parties). |
| `generate_people` | `true` | Create a yearly highlight reel for each named person in Noodle Gallery. |
| `generate_together` | `true` | Create a reel of photos featuring your top people together. |
| `generate_pets` | `true` | Create a yearly pets highlight reel via Noodle Gallery smart search. |
| `generate_favourites` | `true` | Create a yearly `Best of <Year>` reel from favourited items. |
| `generate_throwbacks` | `true` | Create an "On This Week" multi-year throwback reel. |
| `generate_themes` | `true` | Create smart-search theme reels (Beach & Sea, Food & Dining, Sunsets, Concerts). |
| `min_week_assets` | `10` | Minimum photo/video count required for a weekly reel. |
| `min_person_assets` | `20` | Minimum photo/video count required for a person reel. |
| `min_pet_assets` | `15` | Minimum photo/video count required for a pet reel. |
| `min_album_assets` | `20` | Minimum photo/video count required for an album reel. |
| `include_albums` | `[]` | If non-empty, only generate reels for these album names. |
| `exclude_albums` | `[]` | Album names to always skip (`output_album_name` is always skipped). |
| `target_ratio` | `0.25` | Fraction of items to select per reel (e.g. `0.25` of 200 = 50 items). |
| `min_items` / `max_items` | `12` / `60` | Lower and upper bounds on selected items per reel. |
| `photo_duration` | `3.5` | Seconds per photo. |
| `video_clip_duration` | `5.0` | Maximum seconds per video clip (music ducks automatically under video audio). |
| `video_clip_mode` | `best` | How videos are trimmed: `best` (finds the liveliest audio-energy window), `full` (keeps full clip up to 60s), or `start` (takes the opening seconds). |
| `orientation` | `portrait` | `portrait` (`1080×1920`, phone-first) or `landscape` (`1920×1080`). |
| `llm_base_url` | `""` | Optional OpenAI-compatible base URL (e.g. `https://generativelanguage.googleapis.com/v1beta/openai` or `http://192.168.1.10:11434/v1`). |
| `llm_api_key` | `""` | Optional API key for the vision LLM. |
| `llm_model` | `""` | Vision model name (e.g. `gemini-2.5-flash`, `gpt-4o-mini`, `qwen2.5vl`). |
| `llm_min_score` | `5` | Minimum 1–10 score required to include a photo (hire cars/receipts typically score 1–2). |
| `llm_batch_size` | `10` | Thumbnails sent per LLM call. |
| `tz` | `UTC` | IANA timezone identifier. |
