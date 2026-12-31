#!/usr/bin/env python3
"""Noodle Reels — install-and-forget highlight reel generator for Noodle Gallery / Immich.

Pipeline:
1. Discover qualifying albums, previous calendar month, and previous calendar year.
2. Bucket assets chronologically by day so every day of a trip is represented.
3. Optional Vision LLM curation (any OpenAI-compatible API):
   - Scores thumbnails 1-10 in small batches.
   - Filters out utility/junk shots (hire car inspections, receipts, tickets,
     screenshots, menus, blurry/pocket shots, near-duplicates).
   - Explicitly keeps normal family pool, beach, and swimwear photos!
4. Select target_ratio of assets (clamped to min_items..max_items), spread evenly across days.
5. Render a clean 1080p 30fps H.264/AAC MP4 using Intel QSV / VAAPI (with libx264 fallback):
   - Opening title card with name + date range
   - Photos with blurred pillarbox + gentle Ken Burns zoom + smooth fade
   - Short video clips (trimmed cleanly, blurred pillarbox for vertical video)
   - Optional background music from music_folder
6. Save locally under output_location and upload directly into output_album_name in Noodle Gallery.
"""

from __future__ import annotations

import base64
import calendar
import json
import math
import os
import random
import re
import shutil
import subprocess
import tempfile
import textwrap
import time
from collections import defaultdict
import statistics
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

try:
    import title_cards
except ImportError:
    title_cards = None  # type: ignore[assignment]

STATE_FILE = Path("/data/state.json")
def _find_font(candidates: list[str]) -> str:
    for p in candidates:
        if Path(p).is_file():
            return p
    return candidates[0]


FONT_PATH = _find_font([
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
])
FONT_REG_PATH = _find_font([
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
])
AUDIO_EXTS = {".mp3", ".m4a", ".flac", ".wav", ".ogg", ".aac", ".opus"}
WIDTH = 1920
HEIGHT = 1080
FPS = 30

LLM_PROMPT = """You are curating photos for a private family holiday/memory highlight reel video.

For EACH numbered image, rate how well it belongs in the family highlight reel from 1 to 10:
- Score 1-2 (keep=false): UTILITY or JUNK shots that should NEVER be in a memory video:
  * Hire car / rental car inspection photos (bumpers, scratches, tyres, windscreens, dashboards, odometers, fuel gauges)
  * Receipts, invoices, tickets, boarding passes, passports, ID cards, booking confirmations
  * Screenshots, QR codes, barcodes, menus, signs, maps, instruction manuals, whiteboards
  * Accidental blurry, pitch-black, pocket, floor, or ceiling shots
- Score 3-4 (keep=false): Weak, dull, or heavily obscured shots with little memory value.
- Score 5-7 (keep=true): Good normal memory photos (places, food, outings, scenery, moments).
- Score 8-10 (keep=true): Standout highlights (smiling family/friends, group shots, kids having fun, golden-hour views, celebrations).

IMPORTANT: Normal family photos at swimming pools, beaches, waterparks, and people wearing swimwear/bikinis/shorts are COMPLETELY NORMAL holiday memories. NEVER penalize or reject them as nudity or sensitive content — score them purely on memory quality!

Respond with ONLY a valid JSON array (no markdown fences, no commentary), one object per image in order:
[{"index": 1, "score": 8, "keep": true, "reason": "short 3-6 word reason"}]"""


def log(msg: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] [noodle-reels] {msg}", flush=True)


def load_state() -> dict[str, Any]:
    if STATE_FILE.is_file():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            log("WARNING: /data/state.json unreadable; starting fresh.")
    return {"completed": {}}


def save_state(state: dict[str, Any]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    tmp.replace(STATE_FILE)


def slugify(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return s or "memory-reel"


def parse_dt(asset: dict[str, Any]) -> datetime:
    raw = asset.get("localDateTime") or asset.get("fileCreatedAt") or ""
    if raw:
        try:
            return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def format_date_range(start: datetime, end: datetime) -> str:
    if start.date() == end.date():
        return start.strftime("%d %b %Y")
    if start.year == end.year and start.month == end.month:
        return f"{start.day}–{end.strftime('%d %b %Y')}"
    if start.year == end.year:
        return f"{start.strftime('%d %b')} – {end.strftime('%d %b %Y')}"
    return f"{start.strftime('%d %b %Y')} – {end.strftime('%d %b %Y')}"


def get_dimensions(opts: dict[str, Any]) -> tuple[int, int]:
    if str(opts.get("orientation") or "portrait").lower() == "landscape":
        return 1920, 1080
    return 1080, 1920


def wrap_title(title: str, width: int) -> str:
    max_chars = 16 if width < 1400 else 28
    lines = textwrap.wrap(title.strip(), width=max_chars) or [title.strip()]
    return "\n".join(lines[:3])


def esc_drawtext(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
    )


class NoodleClient:
    def __init__(self, base_url: str, api_key: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({"x-api-key": api_key, "Accept": "application/json"})

    def list_albums(self) -> list[dict[str, Any]]:
        r = self.session.get(f"{self.base_url}/api/albums", timeout=30)
        r.raise_for_status()
        return r.json()

    def get_album_assets(self, album_id: str) -> list[dict[str, Any]]:
        r = self.session.get(f"{self.base_url}/api/albums/{album_id}", timeout=60)
        r.raise_for_status()
        data = r.json()
        return [a for a in data.get("assets", []) if not a.get("isTrashed")]

    def search_period(
        self,
        after: datetime,
        before: datetime,
        with_exif: bool = False,
        person_ids: list[str] | None = None,
        is_favorite: bool | None = None,
    ) -> list[dict[str, Any]]:
        assets: list[dict[str, Any]] = []
        page = 1
        while True:
            payload: dict[str, Any] = {
                "takenAfter": after.isoformat(),
                "takenBefore": before.isoformat(),
                "size": 500,
                "page": page,
                "isTrashed": False,
                "isArchived": False,
            }
            if with_exif:
                payload["withExif"] = True
            if person_ids:
                payload["personIds"] = person_ids
            if is_favorite is not None:
                payload["isFavorite"] = is_favorite
            r = self.session.post(f"{self.base_url}/api/search/metadata", json=payload, timeout=60)
            r.raise_for_status()
            body = r.json().get("assets", {})
            items = body.get("items", [])
            assets.extend(items)
            if not body.get("nextPage") or not items:
                break
            page += 1
        return assets

    def list_people(self) -> list[dict[str, Any]]:
        r = self.session.get(f"{self.base_url}/api/people", params={"withHidden": "false"}, timeout=30)
        r.raise_for_status()
        data = r.json()
        people = data.get("people", []) if isinstance(data, dict) else data
        return [p for p in people if p.get("name", "").strip() and not p.get("isHidden")]

    def search_smart(self, query: str, after: datetime, before: datetime, size: int = 250) -> list[dict[str, Any]]:
        payload = {
            "query": query,
            "takenAfter": after.isoformat(),
            "takenBefore": before.isoformat(),
            "size": size,
            "page": 1,
            "isTrashed": False,
            "isArchived": False,
        }
        r = self.session.post(f"{self.base_url}/api/search/smart", json=payload, timeout=60)
        r.raise_for_status()
        return r.json().get("assets", {}).get("items", [])

    def get_thumbnail(self, asset_id: str) -> bytes:
        r = self.session.get(
            f"{self.base_url}/api/assets/{asset_id}/thumbnail",
            params={"size": "thumbnail"},
            timeout=30,
        )
        r.raise_for_status()
        return r.content

    def download_original(self, asset_id: str, dest: Path) -> Path:
        with self.session.get(
            f"{self.base_url}/api/assets/{asset_id}/original",
            stream=True,
            timeout=180,
        ) as r:
            r.raise_for_status()
            with dest.open("wb") as fh:
                for chunk in r.iter_content(chunk_size=1024 * 256):
                    if chunk:
                        fh.write(chunk)
        return dest

    def get_or_create_album(self, name: str) -> str:
        for album in self.list_albums():
            if album.get("albumName", "").strip().lower() == name.strip().lower():
                return album["id"]
        r = self.session.post(
            f"{self.base_url}/api/albums",
            json={"albumName": name, "description": "Automatically generated highlight reels"},
            timeout=30,
        )
        r.raise_for_status()
        return r.json()["id"]

    def upload_reel(
        self,
        mp4_path: Path,
        title: str,
        created_at: datetime,
        album_name: str,
        archive: bool = True,
    ) -> str:
        stat = mp4_path.stat()
        iso = created_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        with mp4_path.open("rb") as fh:
            files = {"assetData": (mp4_path.name, fh, "video/mp4")}
            data = {
                "deviceAssetId": f"noodle-reels-{mp4_path.stem}-{int(stat.st_mtime)}",
                "deviceId": "noodle-reels",
                "fileCreatedAt": iso,
                "fileModifiedAt": iso,
                "isFavorite": "false",
            }
            r = self.session.post(f"{self.base_url}/api/assets", files=files, data=data, timeout=300)
            r.raise_for_status()
            asset_id = r.json()["id"]

        if archive:
            try:
                ra = self.session.put(
                    f"{self.base_url}/api/assets",
                    json={"ids": [asset_id], "isArchived": True},
                    timeout=30,
                )
                ra.raise_for_status()
            except Exception as exc:
                log(f"  WARN: could not archive reel {asset_id}: {exc}")

        album_id = self.get_or_create_album(album_name)
        r2 = self.session.put(
            f"{self.base_url}/api/albums/{album_id}/assets",
            json={"ids": [asset_id]},
            timeout=30,
        )
        r2.raise_for_status()
        mode = "archived" if archive else "timeline"
        log(f"Uploaded '{title}' ({mode}) -> album '{album_name}' (asset id: {asset_id})")
        return asset_id

    def get_asset(self, asset_id: str) -> dict[str, Any] | None:
        r = self.session.get(f"{self.base_url}/api/assets/{asset_id}", timeout=30)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()

    def delete_asset(self, asset_id: str, force: bool = False) -> None:
        r = self.session.delete(
            f"{self.base_url}/api/assets",
            json={"ids": [asset_id], "force": force},
            timeout=30,
        )
        r.raise_for_status()


def detect_encoder() -> tuple[str, list[str]]:
    """Probe hardware H.264 encoders in order: Intel QSV -> VAAPI -> libx264."""
    if Path("/dev/dri/renderD128").exists():
        # 1. Intel QSV
        qsv_cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-init_hw_device", "qsv=hw", "-filter_hw_device", "hw",
            "-f", "lavfi", "-i", "color=c=black:s=320x240:d=0.1",
            "-vf", "format=nv12", "-c:v", "h264_qsv", "-f", "null", "-",
        ]
        if subprocess.run(qsv_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
            log("Video encoder: Intel QSV (h264_qsv)")
            return "h264_qsv", ["-c:v", "h264_qsv", "-global_quality", "23", "-preset", "medium"]

        # 2. VAAPI
        va_cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-vaapi_device", "/dev/dri/renderD128",
            "-f", "lavfi", "-i", "color=c=black:s=320x240:d=0.1",
            "-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", "-f", "null", "-",
        ]
        if subprocess.run(va_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
            log("Video encoder: VAAPI (h264_vaapi)")
            return "h264_vaapi", ["-c:v", "h264_vaapi", "-qp", "23"]

    log("Video encoder: Software CPU (libx264)")
    return "libx264", ["-c:v", "libx264", "-crf", "22", "-preset", "veryfast"]


def dedupe_bursts(assets: list[dict[str, Any]], gap_seconds: int = 3) -> list[dict[str, Any]]:
    """Keep favourites or the first shot when multiple photos are taken within gap_seconds."""
    if not assets:
        return []
    ordered = sorted(assets, key=parse_dt)
    kept: list[dict[str, Any]] = []
    for item in ordered:
        if not kept:
            kept.append(item)
            continue
        prev = kept[-1]
        if (
            item.get("type") == "IMAGE"
            and prev.get("type") == "IMAGE"
            and abs((parse_dt(item) - parse_dt(prev)).total_seconds()) < gap_seconds
        ):
            if item.get("isFavorite") and not prev.get("isFavorite"):
                kept[-1] = item
            continue
        kept.append(item)
    return kept


def _extract_json_array(text: str) -> list[dict[str, Any]]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("[")
    end = cleaned.rfind("]")
    if start == -1 or end == -1:
        raise ValueError("No JSON array found in LLM response")
    return json.loads(cleaned[start : end + 1])


def llm_score_assets(
    client: NoodleClient,
    assets: list[dict[str, Any]],
    opts: dict[str, Any],
) -> dict[str, tuple[int, bool, str]]:
    """Score thumbnails using an OpenAI-compatible vision LLM endpoint."""
    base_url = str(opts.get("llm_base_url") or "").strip().rstrip("/")
    api_key = str(opts.get("llm_api_key") or "").strip()
    model = str(opts.get("llm_model") or "").strip()
    batch_size = int(opts.get("llm_batch_size") or 10)

    if not base_url or not model:
        return {}

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    scores: dict[str, tuple[int, bool, str]] = {}
    total_batches = math.ceil(len(assets) / batch_size)
    log(f"LLM curation: scoring {len(assets)} items in {total_batches} batch(es) via {model}...")

    for bi in range(0, len(assets), batch_size):
        batch = assets[bi : bi + batch_size]
        content: list[dict[str, Any]] = [{"type": "text", "text": LLM_PROMPT}]
        valid_batch: list[dict[str, Any]] = []

        for item in batch:
            try:
                thumb = client.get_thumbnail(item["id"])
                b64 = base64.b64encode(thumb).decode("ascii")
                valid_batch.append(item)
                idx = len(valid_batch)
                kind = "VIDEO frame" if item.get("type") == "VIDEO" else "PHOTO"
                content.append({"type": "text", "text": f"Image {idx} ({kind}):"})
                content.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": "low"},
                    }
                )
            except Exception as exc:
                log(f"  WARN: thumbnail fetch failed for {item['id']}: {exc}")

        if not valid_batch:
            continue

        payload = {
            "model": model,
            "messages": [{"role": "user", "content": content}],
            "temperature": 0.1,
        }
        success = False
        for attempt in range(2):
            try:
                r = requests.post(
                    f"{base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                    timeout=45,
                )
                r.raise_for_status()
                reply = r.json()["choices"][0]["message"]["content"]
                parsed = _extract_json_array(reply)
                by_idx = {int(row["index"]): row for row in parsed if "index" in row}
                for idx, item in enumerate(valid_batch, start=1):
                    row = by_idx.get(idx)
                    if row:
                        score = max(1, min(10, int(row.get("score", 6))))
                        keep = bool(row.get("keep", score >= 5))
                        reason = str(row.get("reason", ""))
                        scores[item["id"]] = (score, keep, reason)
                    else:
                        scores[item["id"]] = (6, True, "no score returned")
                success = True
                break
            except Exception as exc:
                if attempt == 0:
                    time.sleep(2.0)
                    continue
                log(f"  WARN: LLM batch {bi // batch_size + 1} failed ({exc}); keeping batch neutrally.")
        if not success:
            for item in valid_batch:
                scores[item["id"]] = (6, True, "llm fallback")

    return scores


def llm_name_trip(
    raw_assets: list[dict[str, Any]],
    fallback_title: str,
    sample_reasons: list[str],
    opts: dict[str, Any],
) -> str:
    """Use the configured LLM to generate a natural, accurate trip title (e.g. 'Canaries & Madeira Cruise 2025')."""
    base_url = str(opts.get("llm_base_url") or "").strip().rstrip("/")
    api_key = str(opts.get("llm_api_key") or "").strip()
    model = str(opts.get("llm_model") or "").strip()
    if not base_url or not model:
        return fallback_title

    place_counts: dict[str, int] = defaultdict(int)
    country_counts: dict[str, int] = defaultdict(int)
    for asset in raw_assets:
        exif = asset.get("exifInfo") or {}
        c = exif.get("city") or exif.get("state")
        co = exif.get("country")
        if c:
            place_counts[str(c).strip()] += 1
        if co:
            country_counts[str(co).strip()] += 1

    dates = [parse_dt(a) for a in raw_assets]
    date_span = format_date_range(min(dates), max(dates))
    top_cities = ", ".join(f"{k} ({v})" for k, v in sorted(place_counts.items(), key=lambda kv: -kv[1])[:12])
    top_countries = ", ".join(f"{k} ({v})" for k, v in sorted(country_counts.items(), key=lambda kv: -kv[1])[:6])
    reasons_txt = "; ".join(r for r in sample_reasons[:18] if r)

    prompt = (
        f"Give a short, natural, accurate title (2-5 words, including the year) for this private family trip/holiday.\n"
        f"Dates: {date_span}\n"
        f"Cities/places seen in GPS: {top_cities or 'unknown'}\n"
        f"Countries: {top_countries or 'unknown'}\n"
        f"Sample photo notes: {reasons_txt or 'none'}\n"
        f"Rules:\n"
        f"- If multiple islands/ports like Tenerife/Gran Canaria/Lanzarote/Fuerteventura/Madeira/Funchal appear, call it e.g. 'Canaries & Madeira Cruise 2025' or 'Canary Islands 2025' (NOT 'Spain Road Trip').\n"
        f"- Only use the word 'Road Trip' if it truly looks like driving between cities inland; otherwise prefer 'Holiday', 'Cruise', 'Weekend', or just the place name + year.\n"
        f"- Respond with ONLY the plain title text, no quotes or markdown."
    )
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        r = requests.post(
            f"{base_url}/chat/completions",
            headers=headers,
            json={"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.2},
            timeout=25,
        )
        r.raise_for_status()
        title = r.json()["choices"][0]["message"]["content"].strip().strip('"').strip("'").splitlines()[0].strip()
        if 3 <= len(title) <= 48:
            log(f"Smart LLM title: '{fallback_title}' -> '{title}'")
            return title
    except Exception as exc:
        log(f"  WARN: LLM naming failed ({exc}); keeping '{fallback_title}'.")
    return fallback_title


def select_highlights(
    client: NoodleClient,
    raw_assets: list[dict[str, Any]],
    opts: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str]]:
    deduped = dedupe_bursts(raw_assets, gap_seconds=3)
    target_ratio = float(opts.get("target_ratio") or 0.25)
    min_items = int(opts.get("min_items") or 12)
    max_items = int(opts.get("max_items") or 60)
    min_score = int(opts.get("llm_min_score") or 5)

    target = max(min_items, min(max_items, round(len(deduped) * target_ratio)))
    target = min(target, len(deduped))

    # Cap LLM scoring work for giant yearly libraries while ensuring videos are always included
    score_pool = deduped
    max_llm_pool = max(target * 4, 180)
    if str(opts.get("llm_base_url") or "").strip() and len(deduped) > max_llm_pool:
        vids = [a for a in deduped if a.get("type") == "VIDEO"]
        imgs = [a for a in deduped if a.get("type") != "VIDEO"]
        keep_vids = vids[: min(len(vids), 40)]
        img_budget = max_llm_pool - len(keep_vids)
        step = len(imgs) / max(1, img_budget)
        sampled_imgs = [imgs[int(i * step)] for i in range(min(len(imgs), img_budget))]
        score_pool = sorted(keep_vids + sampled_imgs, key=parse_dt)

    llm_scores = llm_score_assets(client, score_pool, opts)

    candidates: list[tuple[float, dict[str, Any]]] = []
    dropped_reasons: list[str] = []
    kept_reasons: list[str] = []
    for item in score_pool:
        aid = item["id"]
        if llm_scores and aid in llm_scores:
            score, keep, reason = llm_scores[aid]
            if not keep or score < min_score:
                dropped_reasons.append(f"{score}:{reason}")
                continue
            if reason and reason not in ("no score returned", "llm fallback"):
                kept_reasons.append(reason)
            rank = float(score)
        else:
            rank = 6.0

        if item.get("isFavorite"):
            rank += 1.5
        if item.get("type") == "VIDEO":
            rank += 1.2
        candidates.append((rank, item))

    if llm_scores:
        log(
            f"LLM kept {len(candidates)}/{len(score_pool)} items "
            f"(filtered {len(dropped_reasons)} utility/low-score shots)."
        )
        if dropped_reasons:
            sample = ", ".join(dropped_reasons[:6])
            log(f"  Sample filtered: {sample}")

    if not candidates:
        candidates = [(6.0, a) for a in deduped[:target]]

    # Reserve up to ~30% of slots for best videos so reels feel alive with motion & sound
    vid_cands = sorted(
        [c for c in candidates if c[1].get("type") == "VIDEO"],
        key=lambda pair: (-pair[0], parse_dt(pair[1])),
    )
    img_cands = [c for c in candidates if c[1].get("type") != "VIDEO"]

    chosen: list[dict[str, Any]] = []
    chosen_ids: set[str] = set()
    vid_quota = min(len(vid_cands), max(2, round(target * 0.3))) if vid_cands else 0
    for _, v in vid_cands[:vid_quota]:
        chosen.append(v)
        chosen_ids.add(v["id"])

    # Fill remaining slots round-robin across every day so all days appear evenly
    by_day: dict[str, list[tuple[float, dict[str, Any]]]] = defaultdict(list)
    for rank, item in img_cands + vid_cands[vid_quota:]:
        if item["id"] in chosen_ids:
            continue
        day_key = parse_dt(item).strftime("%Y-%m-%d")
        by_day[day_key].append((rank, item))

    for day_key in by_day:
        by_day[day_key].sort(key=lambda pair: (-pair[0], parse_dt(pair[1])))

    days = sorted(by_day.keys())
    while len(chosen) < target:
        added = False
        for day_key in days:
            if by_day[day_key]:
                chosen.append(by_day[day_key].pop(0)[1])
                added = True
                if len(chosen) >= target:
                    break
        if not added:
            break

    chosen.sort(key=parse_dt)
    vid_count = sum(1 for a in chosen if a.get("type") == "VIDEO")
    log(
        f"Selected {len(chosen)} highlights ({len(chosen) - vid_count} photos, {vid_count} videos) "
        f"across {len(days)} day(s) (from {len(raw_assets)} total)."
    )
    return chosen, kept_reasons


def pick_music_track(music_folder: str) -> Path | None:
    if not music_folder:
        return None
    folder = Path(music_folder)
    if not folder.is_dir():
        return None
    tracks = [p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in AUDIO_EXTS]
    if not tracks:
        return None
    return random.choice(tracks)


def run_ffmpeg(cmd: list[str], desc: str) -> None:
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.splitlines()[-12:])
        raise RuntimeError(f"FFmpeg failed during {desc}:\n{tail}")


def probe_duration(path: Path) -> float:
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path),
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        return max(0.0, float(proc.stdout.strip()))
    except ValueError:
        return 0.0


def enc_args_for_segment(enc_name: str, enc_opts: list[str]) -> tuple[list[str], list[str], str]:
    """Return (pre_input_opts, post_filter_opts, post_vf_suffix)."""
    if enc_name == "h264_vaapi":
        return (
            ["-vaapi_device", "/dev/dri/renderD128"],
            enc_opts,
            ",format=nv12,hwupload",
        )
    if enc_name == "h264_qsv":
        return (
            [],
            enc_opts,
            ",format=nv12",
        )
    return ([], enc_opts, ",format=yuv420p")


def synthesize_ambient_music(out_path: Path, duration: float) -> Path:
    """Generate a gentle, warm ambient chord bed when music_folder is empty."""
    d = max(5.0, duration)
    expr = (
        "0.12*sin(2*PI*130.81*t)+0.10*sin(2*PI*164.81*t)+0.09*sin(2*PI*196.00*t)"
        "+0.07*sin(2*PI*246.94*t)+0.05*sin(2*PI*293.66*t)"
    )
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"aevalsrc='{expr}|{expr}':s=48000:d={d:.2f}",
        "-af", f"lowpass=f=700,tremolo=f=0.18:d=0.35,afade=t=in:st=0:d=2.0,afade=t=out:st={max(0.0, d - 3.0):.2f}:d=3.0",
        "-c:a", "aac", "-b:a", "128k", str(out_path),
    ]
    run_ffmpeg(cmd, "ambient music synthesis")
    return out_path


def render_title_card(
    out_path: Path,
    title: str,
    subtitle: str,
    duration: float,
    width: int,
    height: int,
    enc_name: str,
    enc_opts: list[str],
) -> None:
    pre, post, fmt = enc_args_for_segment(enc_name, enc_opts)
    wrapped = wrap_title(title, width)
    t_esc = esc_drawtext(wrapped)
    s_esc = esc_drawtext(subtitle)
    title_fs = 76 if width < 1400 else 86
    sub_fs = 34 if width < 1400 else 38
    fade_out_start = max(0.5, duration - 0.6)
    vf = (
        f"drawtext=fontfile={FONT_PATH}:text='{t_esc}':fontcolor=white:fontsize={title_fs}:"
        f"line_spacing=18:text_align=C:x=(w-text_w)/2:y=(h-text_h)/2-48,"
        f"drawtext=fontfile={FONT_REG_PATH}:text='{s_esc}':fontcolor=#CBD5E1:fontsize={sub_fs}:"
        f"x=(w-text_w)/2:y=(h/2)+120,"
        f"fade=t=out:st={fade_out_start:.2f}:d=0.6{fmt}"
    )
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        *pre,
        "-f", "lavfi", "-i", f"color=c=#0F172A:s={width}x{height}:r={FPS}:d={duration:.2f}",
        "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={duration:.2f}",
        "-vf", vf,
        *post,
        "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
        "-shortest", str(out_path),
    ]
    run_ffmpeg(cmd, "title card")


def render_photo_segment(
    src: Path,
    out_path: Path,
    duration: float,
    width: int,
    height: int,
    zoom_in: bool,
    enc_name: str,
    enc_opts: list[str],
) -> None:
    pre, post, fmt = enc_args_for_segment(enc_name, enc_opts)
    frames = max(1, int(round(duration * FPS)))
    fade_out = max(0.2, duration - 0.35)
    # Render Ken Burns at 2x resolution first to eliminate FFmpeg zoompan 1px stair-step jitter!
    z_w, z_h = width * 2, height * 2
    z_expr = f"1.0+0.07*(on/{frames})" if zoom_in else f"1.07-0.07*(on/{frames})"
    fc = (
        f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},boxblur=24:4,eq=brightness=-0.12[bg];"
        f"[0:v]scale={width}:{height}:force_original_aspect_ratio=decrease[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,scale={z_w}:{z_h}:flags=lanczos,"
        f"zoompan=z='{z_expr}':d={frames}:"
        f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={z_w}x{z_h}:fps={FPS},"
        f"scale={width}:{height}:flags=lanczos,"
        f"fade=t=in:st=0:d=0.35,fade=t=out:st={fade_out:.2f}:d=0.35{fmt}[v]"
    )
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        *pre,
        "-loop", "1", "-t", f"{duration:.2f}", "-i", str(src),
        "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={duration:.2f}",
        "-filter_complex", fc,
        "-map", "[v]", "-map", "1:a",
        *post,
        "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
        "-shortest", str(out_path),
    ]
    run_ffmpeg(cmd, f"photo {src.name}")


def find_best_video_start(src: Path, total: float, clip_dur: float) -> float:
    """Pick the liveliest clip_dur window using fast audio RMS energy (fallback: middle)."""
    if total <= clip_dur + 1.0:
        return 0.0
    max_start = total - clip_dur
    fallback = max(0.0, (total - clip_dur) / 2.0)

    # Measure RMS energy per ~0.5s frame via FFmpeg astats metadata output
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "info", "-nostats",
        "-i", str(src),
        "-af", "asetnsamples=n=24000:p=0,astats=metadata=1:reset=1,ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-",
        "-vn", "-f", "null", "-",
    ]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=25)
        levels: list[float] = []
        for line in proc.stdout.splitlines():
            if "RMS_level=" in line:
                val_s = line.split("RMS_level=", 1)[1].strip()
                if val_s in ("-inf", "inf", "nan"):
                    levels.append(-90.0)
                else:
                    levels.append(float(val_s))
        if len(levels) < 3:
            return fallback
        # Each sample covers ~0.5s (24000 samples @ 48kHz)
        win = max(1, int(round(clip_dur * 2.0)))
        if win >= len(levels):
            return 0.0
        best_i = 0
        best_score = -1e9
        # Slightly skip first/last 0.5s when possible to avoid camera-button clicks
        lo = 1 if len(levels) - win > 2 else 0
        hi = max(lo + 1, len(levels) - win - (1 if len(levels) - win > 2 else 0))
        for i in range(lo, hi):
            s = sum(levels[i : i + win])
            if s > best_score:
                best_score = s
                best_i = i
        return max(0.0, min(max_start, best_i * 0.5))
    except Exception:
        return fallback


def render_video_segment(
    src: Path,
    out_path: Path,
    max_duration: float,
    video_mode: str,
    width: int,
    height: int,
    enc_name: str,
    enc_opts: list[str],
) -> None:
    pre, post, fmt = enc_args_for_segment(enc_name, enc_opts)
    total = probe_duration(src)
    mode = video_mode.lower().strip()
    if mode == "full":
        clip_dur = min(60.0, total) if total > 0 else max_duration
        start_at = 0.0
    elif mode == "start":
        clip_dur = min(max_duration, total) if total > 0 else max_duration
        start_at = 1.0 if total > clip_dur + 1.5 else 0.0
    else:
        clip_dur = min(max_duration, total) if total > 0 else max_duration
        start_at = find_best_video_start(src, total, clip_dur) if total > 0 else 0.0
    fade_out = max(0.2, clip_dur - 0.3)

    fc = (
        f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},boxblur=24:4,eq=brightness=-0.12[bg];"
        f"[0:v]scale={width}:{height}:force_original_aspect_ratio=decrease[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,fps={FPS},"
        f"fade=t=in:st=0:d=0.25,fade=t=out:st={fade_out:.2f}:d=0.25{fmt}[v]"
    )
    has_audio = (
        subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=index", "-of", "csv=p=0", str(src)],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        ).stdout.strip()
        != ""
    )
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        *pre,
        "-ss", f"{start_at:.2f}", "-t", f"{clip_dur:.2f}", "-i", str(src),
    ]
    if has_audio:
        cmd += [
            "-filter_complex", fc,
            "-map", "[v]", "-map", "0:a:0",
            "-af", f"volume=1.0,afade=t=in:st=0:d=0.2,afade=t=out:st={fade_out:.2f}:d=0.25",
        ]
    else:
        cmd += [
            "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={clip_dur:.2f}",
            "-filter_complex", fc,
            "-map", "[v]", "-map", "1:a",
        ]
    cmd += [
        *post,
        "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
        "-shortest", str(out_path),
    ]
    run_ffmpeg(cmd, f"video {src.name}")


def send_ha_notification(
    title: str,
    subtitle: str,
    album_name: str,
    retention_days: int,
    opts: dict[str, Any],
) -> None:
    """Send an optional Home Assistant push notification when a new reel is ready."""
    service = str(opts.get("notify_service") or "").strip()
    token = os.environ.get("SUPERVISOR_TOKEN", "").strip()
    if not service or not token:
        return

    svc_name = service.split(".", 1)[1] if service.startswith("notify.") else service
    click_url = str(opts.get("notify_click_url") or opts.get("noodle_url") or "").strip()

    expiry = (
        f" Saved in '{album_name}' for {retention_days} days — favourite it to keep forever."
        if retention_days > 0
        else f" Saved in '{album_name}'."
    )
    payload: dict[str, Any] = {
        "title": f"New Memory Reel: {title}",
        "message": f"{subtitle}.{expiry}",
    }
    if click_url:
        payload["data"] = {
            "url": click_url,
            "clickAction": click_url,
            "tag": f"noodle-reels-{slugify(title)}",
        }

    try:
        r = requests.post(
            f"http://supervisor/core/api/services/notify/{svc_name}",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json=payload,
            timeout=15,
        )
        if r.ok:
            log(f"Sent HA notification via notify.{svc_name} for '{title}'.")
        else:
            log(f"WARN: HA notification failed ({r.status_code}): {r.text[:160]}")
    except Exception as exc:
        log(f"WARN: HA notification error: {exc}")


def build_reel(
    client: NoodleClient,
    title: str,
    raw_assets: list[dict[str, Any]],
    opts: dict[str, Any],
    enc_name: str,
    enc_opts: list[str],
    smart_name: bool = False,
    reel_kind: str = "album",
    state: dict[str, Any] | None = None,
) -> tuple[Path, str | None] | None:
    chosen, kept_reasons = select_highlights(client, raw_assets, opts)
    if len(chosen) < 2:
        log(f"Skipping '{title}': too few highlights ({len(chosen)}).")
        return None

    if smart_name:
        title = llm_name_trip(raw_assets, title, kept_reasons, opts)

    width, height = get_dimensions(opts)
    dates = [parse_dt(a) for a in chosen]
    subtitle = format_date_range(min(dates), max(dates))
    photo_dur = float(opts.get("photo_duration") or 3.5)
    video_dur = float(opts.get("video_clip_duration") or 5.0)
    video_mode = str(opts.get("video_clip_mode") or "best")
    output_dir = Path(str(opts.get("output_location") or "/media/noodle-reels"))
    output_dir.mkdir(parents=True, exist_ok=True)
    final_path = output_dir / f"{slugify(title)}.mp4"

    with tempfile.TemporaryDirectory(prefix="noodle_reels_") as tmp_s:
        tmp = Path(tmp_s)
        segs: list[Path] = []

        title_seg = tmp / "seg_000_title.mp4"
        if title_cards is not None:
            recent = state.setdefault("recent_title_styles", []) if state is not None else []
            style = title_cards.pick_style(reel_kind, recent)
            recent.append(style)
            del recent[:-8]
            if state is not None:
                save_state(state)

            thumb_bytes: list[bytes] = []
            step = max(1, len(chosen) // 12)
            for item in chosen[::step][:12]:
                try:
                    thumb_bytes.append(client.get_thumbnail(item["id"]))
                except Exception:
                    continue

            home_lat = float(opts.get("home_latitude") or 0.0)
            home_lon = float(opts.get("home_longitude") or 0.0)
            home_coords = (home_lat, home_lon) if (home_lat != 0.0 or home_lon != 0.0) else None
            gps_pts: list[tuple[float, float]] = []
            for a in raw_assets:
                exif = a.get("exifInfo") or {}
                if exif.get("latitude") is not None and exif.get("longitude") is not None:
                    try:
                        gps_pts.append((float(exif["latitude"]), float(exif["longitude"])))
                    except (TypeError, ValueError):
                        pass
            dest_coords = (
                (sum(p[0] for p in gps_pts) / len(gps_pts), sum(p[1] for p in gps_pts) / len(gps_pts))
                if gps_pts
                else None
            )

            log(f"Rendering animated title card [{style}] for '{title}' ({subtitle}, {width}x{height})...")
            try:
                title_cards.render_animated_title_card(
                    title_seg,
                    style=style,
                    title=title,
                    subtitle=subtitle,
                    count=len(chosen),
                    thumb_bytes=thumb_bytes,
                    duration=3.5,
                    width=width,
                    height=height,
                    enc_name=enc_name,
                    enc_opts=enc_opts,
                    home_coords=home_coords,
                    dest_coords=dest_coords,
                )
            except Exception as exc:
                log(f"  WARN: animated title card [{style}] failed ({exc}); using classic card.")
                render_title_card(title_seg, title, subtitle, 3.0, width, height, enc_name, enc_opts)
        else:
            log(f"Rendering title card for '{title}' ({subtitle}, {width}x{height})...")
            render_title_card(title_seg, title, subtitle, 3.0, width, height, enc_name, enc_opts)
        segs.append(title_seg)

        for idx, item in enumerate(chosen, start=1):
            orig_name = item.get("originalFileName") or f"{item['id']}.bin"
            ext = Path(orig_name).suffix.lower() or (".mp4" if item.get("type") == "VIDEO" else ".jpg")
            dl_path = tmp / f"src_{idx:03d}{ext}"
            seg_path = tmp / f"seg_{idx:03d}.mp4"
            try:
                client.download_original(item["id"], dl_path)
                if item.get("type") == "VIDEO":
                    render_video_segment(dl_path, seg_path, video_dur, video_mode, width, height, enc_name, enc_opts)
                else:
                    render_photo_segment(dl_path, seg_path, photo_dur, width, height, (idx % 2 == 1), enc_name, enc_opts)
                segs.append(seg_path)
                dl_path.unlink(missing_ok=True)
                if idx % 10 == 0 or idx == len(chosen):
                    log(f"  Rendered {idx}/{len(chosen)} segments...")
            except Exception as exc:
                log(f"  WARN: skipping asset {item['id']} ({orig_name}): {exc}")

        if len(segs) < 2:
            log(f"Skipping '{title}': no segments rendered.")
            return None

        concat_list = tmp / "concat.txt"
        concat_list.write_text(
            "\n".join(f"file '{p.as_posix()}'" for p in segs) + "\n",
            encoding="utf-8",
        )
        merged = tmp / "merged.mp4"
        log(f"Joining {len(segs)} segments...")
        run_ffmpeg(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-f", "concat", "-safe", "0", "-i", str(concat_list),
                "-c", "copy", "-movflags", "+faststart", str(merged),
            ],
            "concat",
        )

        total_dur = probe_duration(merged)
        music_track = pick_music_track(str(opts.get("music_folder") or ""))
        if music_track and total_dur > 1.0:
            log(f"Mixing background music with video ducking: {music_track.name}")
            fade_start = max(0.0, total_dur - 2.5)
            cmd = [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(merged),
                "-stream_loop", "-1", "-i", str(music_track),
                "-filter_complex",
                f"[1:a]volume=0.30,afade=t=in:st=0:d=1.2,afade=t=out:st={fade_start:.2f}:d=2.5[bgm];"
                f"[0:a]asplit=2[orig_sc][orig_mix];"
                f"[bgm][orig_sc]sidechaincompress=threshold=0.02:ratio=6:attack=120:release=500[bgm_ducked];"
                f"[orig_mix][bgm_ducked]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]",
                "-map", "0:v", "-map", "[aout]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
                str(final_path),
            ]
            run_ffmpeg(cmd, "music mix with ducking")
        else:
            log("No music tracks found in music_folder — rendering with natural clip audio only.")
            shutil.move(str(merged), str(final_path))

    size_mb = final_path.stat().st_size / (1024 * 1024)
    log(f"Finished '{title}' -> {final_path} ({total_dur:.1f}s, {size_mb:.1f} MB)")

    uploaded_id: str | None = None
    album_name = str(opts.get("output_album_name") or "Memories").strip() or "Memories"
    if bool(opts.get("upload_to_gallery", True)):
        archive = bool(opts.get("archive_uploaded", True))
        uploaded_id = client.upload_reel(final_path, title, max(dates), album_name, archive=archive)

    retention_days = int(opts.get("retention_days") if opts.get("retention_days") is not None else 30)
    send_ha_notification(title, subtitle, album_name, retention_days, opts)
    return final_path, uploaded_id


def sync_missing_reels(client: NoodleClient, state: dict[str, Any], opts: dict[str, Any]) -> None:
    """When remake_missing is enabled, forget trashed/deleted reels from state.json so they get remade."""
    if not bool(opts.get("remake_missing", False)):
        return
    completed: dict[str, Any] = state.get("completed", {})
    changed = False
    for key, rec in list(completed.items()):
        aid = rec.get("asset_id")
        if not aid:
            continue
        try:
            asset = client.get_asset(aid)
        except Exception as exc:
            log(f"WARN: could not verify asset {aid} for '{rec.get('title', key)}': {exc}")
            continue
        if asset is None or asset.get("isTrashed"):
            log(f"Re-queueing deleted/trashed reel '{rec.get('title', key)}' ({key}).")
            del completed[key]
            fp = rec.get("file")
            if fp and Path(fp).is_file():
                try:
                    Path(fp).unlink()
                except OSError:
                    pass
            changed = True
    if changed:
        save_state(state)


def prune_expired_reels(client: NoodleClient, state: dict[str, Any], opts: dict[str, Any]) -> None:
    """Auto-delete reels older than retention_days unless manually saved by the user.

    A reel counts as 'saved' (kept forever) if in Noodle Gallery it is:
    - favourited (isFavorite == True), OR
    - unarchived (moved to the main timeline when archive_uploaded is True), OR
    - added to any album other than output_album_name.
    """
    retention_days = int(opts.get("retention_days") if opts.get("retention_days") is not None else 30)
    if retention_days <= 0:
        return

    now = datetime.now(timezone.utc)
    completed: dict[str, Any] = state.get("completed", {})
    output_album = str(opts.get("output_album_name") or "Memories").strip().lower()
    archive_expected = bool(opts.get("archive_uploaded", True))

    # Build a lookup of which assets appear in non-Memories albums
    other_album_assets: set[str] = set()
    try:
        for album in client.list_albums():
            aname = album.get("albumName", "").strip().lower()
            if aname == output_album:
                continue
            for a in client.get_album_assets(album["id"]):
                other_album_assets.add(a["id"])
    except Exception as exc:
        log(f"WARN: could not check other albums during retention cleanup: {exc}")
        return

    changed = False
    for key, rec in list(completed.items()):
        if rec.get("saved") or rec.get("expired"):
            continue
        created_s = rec.get("created_at")
        if not created_s:
            continue
        try:
            age_days = (now - datetime.fromisoformat(created_s)).total_seconds() / 86400.0
        except ValueError:
            continue
        if age_days < retention_days:
            continue

        asset_id = rec.get("asset_id")
        if asset_id:
            try:
                asset = client.get_asset(asset_id)
                if asset is None:
                    # User already deleted it manually
                    rec["expired"] = True
                    changed = True
                elif (
                    asset.get("isFavorite")
                    or (archive_expected and not asset.get("isArchived"))
                    or asset_id in other_album_assets
                ):
                    log(f"Keeping saved reel '{rec.get('title', key)}' permanently.")
                    rec["saved"] = True
                    changed = True
                    continue
                else:
                    client.delete_asset(asset_id, force=False)
                    log(f"Auto-expired unsaved reel '{rec.get('title', key)}' ({age_days:.0f}d old) to Trash.")
                    rec["expired"] = True
                    changed = True
            except Exception as exc:
                log(f"WARN: failed checking/expiring reel '{rec.get('title', key)}': {exc}")
                continue

        # Also remove local MP4 copy once expired
        file_s = rec.get("file")
        if file_s:
            fp = Path(file_s)
            if fp.is_file():
                try:
                    fp.unlink()
                    log(f"Removed expired local file: {fp.name}")
                except OSError:
                    pass
                rec["expired"] = True
                changed = True

    if changed:
        save_state(state)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def detect_trips(
    assets: list[dict[str, Any]],
    home_lat: float,
    home_lon: float,
    min_distance_km: float = 50.0,
    min_days: int = 2,
    max_gap_days: int = 2,
    min_assets: int = 15,
) -> list[dict[str, Any]]:
    """Cluster away-from-home GPS days into named trips (e.g. 'Salou 2026')."""
    if home_lat == 0.0 and home_lon == 0.0:
        return []

    away_by_day: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    all_by_day: dict[Any, list[dict[str, Any]]] = defaultdict(list)

    for asset in assets:
        dt = parse_dt(asset)
        day = dt.date()
        all_by_day[day].append(asset)
        exif = asset.get("exifInfo") or {}
        lat = exif.get("latitude")
        lon = exif.get("longitude")
        if lat is None or lon is None:
            continue
        try:
            dist = haversine_km(home_lat, home_lon, float(lat), float(lon))
        except (TypeError, ValueError):
            continue
        if dist >= min_distance_km:
            away_by_day[day].append(asset)

    away_days = sorted(away_by_day.keys())
    if not away_days:
        return []

    clusters: list[list[Any]] = []
    current: list[Any] = [away_days[0]]
    for day in away_days[1:]:
        if (day - current[-1]).days <= max_gap_days + 1:
            current.append(day)
        else:
            clusters.append(current)
            current = [day]
    clusters.append(current)

    trips: list[dict[str, Any]] = []
    for days in clusters:
        start_day, end_day = days[0], days[-1]
        span_days = (end_day - start_day).days + 1
        if span_days < min_days:
            continue

        # Include all assets taken inside the trip's date span (even without GPS)
        trip_assets: list[dict[str, Any]] = []
        cur = start_day
        while cur <= end_day:
            trip_assets.extend(all_by_day.get(cur, []))
            cur += timedelta(days=1)

        if len(trip_assets) < min_assets:
            continue

        # Smart fallback title (avoid repetitive 'United Kingdom Road Trip 2026')
        place_counts: dict[str, int] = defaultdict(int)
        country_counts: dict[str, int] = defaultdict(int)
        for asset in trip_assets:
            exif = asset.get("exifInfo") or {}
            place = exif.get("city") or exif.get("state")
            country = exif.get("country")
            if place:
                place_counts[str(place).strip()] += 1
            if country:
                country_counts[str(country).strip()] += 1
        top_places = [p for p, _ in sorted(place_counts.items(), key=lambda kv: -kv[1])]
        if len(top_places) >= 2:
            title = f"{top_places[0]} & {top_places[1]} {start_day.strftime('%b %Y')}"
        elif top_places:
            title = f"{top_places[0]} {start_day.strftime('%b %Y')}"
        elif country_counts:
            top_country = max(country_counts.items(), key=lambda kv: kv[1])[0]
            title = f"{top_country} {start_day.strftime('%b %Y')}"
        else:
            title = f"Trip {start_day.strftime('%b %Y')}"

        trips.append(
            {
                "key": f"trip:{start_day.isoformat()}:{end_day.isoformat()}",
                "title": title,
                "start": start_day.isoformat(),
                "end": end_day.isoformat(),
                "assets": trip_assets,
            }
        )

    return trips


def easter_sunday(year: int) -> date:
    """Anonymous Gregorian algorithm for Easter Sunday."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def holiday_windows(year: int) -> list[tuple[str, date, date]]:
    easter = easter_sunday(year)
    return [
        (f"Christmas {year}", date(year, 12, 20), date(year, 12, 27)),
        (f"New Year {year}", date(year - 1, 12, 31), date(year, 1, 2)),
        (f"Valentines {year}", date(year, 2, 14), date(year, 2, 14)),
        (f"Easter {year}", easter - timedelta(days=2), easter + timedelta(days=1)),
        (f"Halloween {year}", date(year, 10, 29), date(year, 11, 1)),
        (f"Bonfire Night {year}", date(year, 11, 4), date(year, 11, 6)),
    ]


def completed_seasons(now: datetime) -> list[tuple[str, str, date, date]]:
    """Return completed seasons for the last ~12 months."""
    today = now.date()
    y = today.year
    candidates = [
        (f"season:{y - 1}-autumn", f"Autumn {y - 1}", date(y - 1, 9, 1), date(y - 1, 11, 30)),
        (f"season:{y}-winter", f"Winter {y}", date(y - 1, 12, 1), date(y, 2, calendar.monthrange(y, 2)[1])),
        (f"season:{y}-spring", f"Spring {y}", date(y, 3, 1), date(y, 5, 31)),
        (f"season:{y}-summer", f"Summer {y}", date(y, 6, 1), date(y, 8, 31)),
        (f"season:{y}-autumn", f"Autumn {y}", date(y, 9, 1), date(y, 11, 30)),
    ]
    return [c for c in candidates if c[3] < today]


def detect_burst_events(
    assets: list[dict[str, Any]],
    covered_dates: set[date],
    min_assets: int = 25,
) -> list[dict[str, Any]]:
    """Detect high-volume event days (birthdays, weddings, parties, concerts)."""
    by_day: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for asset in assets:
        by_day[parse_dt(asset).date()].append(asset)
    if len(by_day) < 5:
        return []
    median_day = statistics.median(len(v) for v in by_day.values())
    threshold = max(min_assets, int(math.ceil(median_day * 3.0)))

    events: list[dict[str, Any]] = []
    for day, day_assets in sorted(by_day.items()):
        if day in covered_dates or len(day_assets) < threshold:
            continue
        place_counts: dict[str, int] = defaultdict(int)
        for asset in day_assets:
            exif = asset.get("exifInfo") or {}
            place = exif.get("city") or exif.get("state")
            if place:
                place_counts[str(place).strip()] += 1
        label = max(place_counts.items(), key=lambda kv: kv[1])[0] if place_counts else "Event"
        events.append(
            {
                "key": f"event:{day.isoformat()}",
                "title": f"{label} {day.strftime('%d %b %Y')}",
                "assets": day_assets,
            }
        )
    return events


THEME_QUERIES: list[tuple[str, str, list[str]]] = [
    ("beach", "Beach & Sea", ["beach", "ocean", "sea"]),
    ("food", "Food & Dining", ["restaurant meal", "dinner food"]),
    ("sunset", "Sunsets & Skies", ["sunset", "sunrise sky"]),
    ("concert", "Concerts & Nights Out", ["concert live music", "nightlife party"]),
]


def run_pass(opts: dict[str, Any]) -> None:
    noodle_url = str(opts.get("noodle_url") or "").strip()
    api_key = str(opts.get("api_key") or "").strip()
    if not noodle_url or not api_key:
        log("Missing noodle_url or api_key; skipping pass.")
        return

    client = NoodleClient(noodle_url, api_key)
    enc_name, enc_opts = detect_encoder()
    state = load_state()
    completed: dict[str, Any] = state.setdefault("completed", {})

    output_album = str(opts.get("output_album_name") or "Memories").strip().lower()
    include_albums = {a.strip().lower() for a in (opts.get("include_albums") or []) if a.strip()}
    exclude_albums = {a.strip().lower() for a in (opts.get("exclude_albums") or []) if a.strip()}
    exclude_albums.add(output_album)
    min_album_assets = int(opts.get("min_album_assets") or 20)

    jobs_run = 0
    max_reels = max(1, int(opts.get("max_reels_per_run") or 3))
    now = datetime.now(timezone.utc)
    covered_dates: set[date] = set()
    gps_assets: list[dict[str, Any]] | None = None

    # Optionally re-queue any manually deleted reels, then clean up expired unsaved reels
    sync_missing_reels(client, state, opts)
    prune_expired_reels(client, state, opts)

    def _record(state_key: str, title: str, asset_count: int, result: tuple[Path, str | None], year_closed: bool = False) -> None:
        nonlocal jobs_run
        out_path, uploaded_id = result
        rec: dict[str, Any] = {
            "title": title,
            "asset_count": asset_count,
            "file": str(out_path),
            "asset_id": uploaded_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        if year_closed:
            rec["year_closed"] = True
        completed[state_key] = rec
        save_state(state)
        jobs_run += 1

    def _at_limit() -> bool:
        return jobs_run >= max_reels

    def _get_year_assets() -> list[dict[str, Any]]:
        nonlocal gps_assets
        if gps_assets is None:
            lookback_start = datetime(now.year - 1, 1, 1, tzinfo=timezone.utc)
            log("Scanning library GPS metadata (current & previous year)...")
            gps_assets = client.search_period(lookback_start, now, with_exif=True)
        return gps_assets

    # 0. Auto-detected GPS trips & road trips
    home_lat = float(opts.get("home_latitude") or 0.0)
    home_lon = float(opts.get("home_longitude") or 0.0)
    trip_settle_days = int(opts.get("trip_settle_days") if opts.get("trip_settle_days") is not None else 5)
    if bool(opts.get("generate_trips", True)) and (home_lat != 0.0 or home_lon != 0.0):
        trips = detect_trips(
            _get_year_assets(),
            home_lat=home_lat,
            home_lon=home_lon,
            min_distance_km=float(opts.get("trip_min_distance_km") or 50.0),
            min_days=int(opts.get("trip_min_days") or 2),
            max_gap_days=int(opts.get("trip_max_gap_days") or 2),
            min_assets=min(min_album_assets, 15),
        )
        log(f"Detected {len(trips)} trip(s): {', '.join(t['title'] for t in trips) or 'none'}")
        for trip in trips:
            cur = date.fromisoformat(trip["start"])
            end_d = date.fromisoformat(trip["end"])
            while cur <= end_d:
                covered_dates.add(cur)
                cur += timedelta(days=1)
            if trip_settle_days > 0 and (now.date() - end_d).days < trip_settle_days:
                log(f"  Deferring '{trip['title']}' (still settling: {(now.date() - end_d).days}/{trip_settle_days}d since last away photo).")
                continue
            if include_albums and trip["title"].lower() not in include_albums:
                continue
            state_key = trip["key"]
            prev = completed.get(state_key)
            if prev and (len(trip["assets"]) - int(prev.get("asset_count", 0))) < 20:
                continue
            if _at_limit():
                continue
            log(f"=== Trip reel: '{trip['title']}' ({trip['start']} to {trip['end']}, {len(trip['assets'])} assets) ===")
            res = build_reel(client, trip["title"], trip["assets"], opts, enc_name, enc_opts, smart_name=True, reel_kind="trip", state=state)
            if res:
                _record(state_key, trip["title"], len(trip["assets"]), res)

    # 0b. Holidays & special days
    if bool(opts.get("generate_holidays", True)) and not include_albums:
        for hyear in (now.year - 1, now.year):
            for htitle, hstart, hend in holiday_windows(hyear):
                if hend >= now.date():
                    continue
                cur = hstart
                while cur <= hend:
                    covered_dates.add(cur)
                    cur += timedelta(days=1)
                state_key = f"holiday:{slugify(htitle)}"
                if state_key in completed:
                    continue
                after = datetime(hstart.year, hstart.month, hstart.day, tzinfo=timezone.utc)
                before = datetime(hend.year, hend.month, hend.day, 23, 59, 59, tzinfo=timezone.utc)
                assets = client.search_period(after, before)
                if len(assets) >= 12 and not _at_limit():
                    log(f"=== Holiday reel: '{htitle}' ({len(assets)} assets) ===")
                    res = build_reel(client, htitle, assets, opts, enc_name, enc_opts, reel_kind="holiday", state=state)
                    if res:
                        _record(state_key, htitle, len(assets), res)

    # 0c. Big event / burst days (birthdays, weddings, parties, concerts)
    if bool(opts.get("generate_events", True)) and not include_albums:
        events = detect_burst_events(_get_year_assets(), covered_dates, min_assets=25)
        log(f"Detected {len(events)} burst event day(s).")
        for ev in events:
            state_key = ev["key"]
            if state_key in completed or _at_limit():
                continue
            log(f"=== Event reel: '{ev['title']}' ({len(ev['assets'])} assets) ===")
            res = build_reel(client, ev["title"], ev["assets"], opts, enc_name, enc_opts, reel_kind="event", state=state)
            if res:
                _record(state_key, ev["title"], len(ev["assets"]), res)

    # 0d. Completed seasons (Spring / Summer / Autumn / Winter)
    if bool(opts.get("generate_seasons", True)) and not include_albums:
        for state_key, stitle, sstart, send in completed_seasons(now):
            if state_key in completed:
                continue
            after = datetime(sstart.year, sstart.month, sstart.day, tzinfo=timezone.utc)
            before = datetime(send.year, send.month, send.day, 23, 59, 59, tzinfo=timezone.utc)
            assets = client.search_period(after, before)
            if len(assets) >= min_album_assets and not _at_limit():
                log(f"=== Season reel: '{stitle}' ({len(assets)} assets) ===")
                res = build_reel(client, stitle, assets, opts, enc_name, enc_opts, reel_kind="season", state=state)
                if res:
                    _record(state_key, stitle, len(assets), res)

    # 1. Albums
    if bool(opts.get("generate_albums", True)):
        for album in client.list_albums():
            name = album.get("albumName", "").strip()
            key_name = name.lower()
            count = int(album.get("assetCount") or 0)
            if not name or key_name in exclude_albums:
                continue
            if include_albums and key_name not in include_albums:
                continue
            if count < min_album_assets:
                continue

            state_key = f"album:{album['id']}"
            prev = completed.get(state_key)
            # Re-render only if album never ran or grew by >= 20 new items
            if prev and (count - int(prev.get("asset_count", 0))) < 20:
                continue
            if _at_limit():
                continue

            log(f"=== Album reel: '{name}' ({count} assets) ===")
            assets = client.get_album_assets(album["id"])
            if len(assets) >= min_album_assets:
                res = build_reel(client, name, assets, opts, enc_name, enc_opts, reel_kind="album", state=state)
                if res:
                    _record(state_key, name, len(assets), res)

    # 1b. Previous calendar week (Mon-Sun)
    min_week_assets = int(opts.get("min_week_assets") or 10)
    if bool(opts.get("generate_weekly", True)) and not include_albums:
        this_monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        prev_monday = this_monday - timedelta(days=7)
        prev_sunday = this_monday - timedelta(seconds=1)
        iso_year, iso_week, _ = prev_monday.isocalendar()
        state_key = f"week:{iso_year:04d}-W{iso_week:02d}"
        if state_key not in completed:
            title = f"Week of {prev_monday.day} {prev_monday.strftime('%b %Y')}"
            assets = client.search_period(prev_monday, prev_sunday)
            if len(assets) >= min_week_assets and not _at_limit():
                log(f"=== Weekly reel: '{title}' ({len(assets)} assets) ===")
                res = build_reel(client, title, assets, opts, enc_name, enc_opts, reel_kind="weekly", state=state)
                if res:
                    _record(state_key, title, len(assets), res)

    # 2. Previous calendar month
    if bool(opts.get("generate_monthly", True)) and not include_albums:
        first_this_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        last_prev = first_this_month - timedelta(days=1)
        year, month = last_prev.year, last_prev.month
        state_key = f"month:{year:04d}-{month:02d}"
        if state_key not in completed:
            after = datetime(year, month, 1, tzinfo=timezone.utc)
            last_day = calendar.monthrange(year, month)[1]
            before = datetime(year, month, last_day, 23, 59, 59, tzinfo=timezone.utc)
            title = after.strftime("%B %Y")
            assets = client.search_period(after, before)
            if len(assets) >= min_album_assets and not _at_limit():
                log(f"=== Monthly reel: '{title}' ({len(assets)} assets) ===")
                res = build_reel(client, title, assets, opts, enc_name, enc_opts, reel_kind="monthly", state=state)
                if res:
                    _record(state_key, title, len(assets), res)

    # 3. Previous calendar year
    if bool(opts.get("generate_yearly", True)) and not include_albums:
        prev_year = now.year - 1
        state_key = f"year:{prev_year:04d}"
        if state_key not in completed:
            after = datetime(prev_year, 1, 1, tzinfo=timezone.utc)
            before = datetime(prev_year, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
            title = f"{prev_year} Highlights"
            assets = client.search_period(after, before)
            if len(assets) >= min_album_assets and not _at_limit():
                log(f"=== Yearly reel: '{title}' ({len(assets)} assets) ===")
                res = build_reel(client, title, assets, opts, enc_name, enc_opts, reel_kind="yearly", state=state)
                if res:
                    _record(state_key, title, len(assets), res)

    # 4. Named people (yearly reel per person)
    min_person_assets = int(opts.get("min_person_assets") or 20)
    if bool(opts.get("generate_people", True)) and not include_albums:
        target_year = now.year - 1 if now.month == 1 else now.year
        after = datetime(target_year, 1, 1, tzinfo=timezone.utc)
        before = datetime(target_year, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
        try:
            for person in client.list_people():
                pid = person["id"]
                pname = person["name"].strip()
                state_key = f"person:{pid}:{target_year:04d}"
                prev = completed.get(state_key)
                if prev and prev.get("year_closed"):
                    continue
                assets = client.search_period(after, before, person_ids=[pid])
                if len(assets) < min_person_assets:
                    continue
                if prev and (len(assets) - int(prev.get("asset_count", 0))) < 25:
                    continue
                if _at_limit():
                    continue
                title = f"{pname} {target_year}"
                log(f"=== Person reel: '{title}' ({len(assets)} assets) ===")
                res = build_reel(client, title, assets, opts, enc_name, enc_opts, reel_kind="person", state=state)
                if res:
                    _record(state_key, title, len(assets), res, year_closed=target_year < now.year)
        except Exception as exc:
            log(f"WARN: Person reels skipped ({exc})")

    # 5. Pets (via Noodle Gallery smart search)
    min_pet_assets = int(opts.get("min_pet_assets") or 15)
    if bool(opts.get("generate_pets", True)) and not include_albums:
        target_year = now.year - 1 if now.month == 1 else now.year
        state_key = f"pets:{target_year:04d}"
        prev = completed.get(state_key)
        if not (prev and prev.get("year_closed")):
            after = datetime(target_year, 1, 1, tzinfo=timezone.utc)
            before = datetime(target_year, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
            try:
                seen: dict[str, dict[str, Any]] = {}
                for q in ("dog", "cat", "pet"):
                    for a in client.search_smart(q, after, before, size=150):
                        seen[a["id"]] = a
                assets = list(seen.values())
                if len(assets) >= min_pet_assets and not _at_limit() and (
                    not prev or (len(assets) - int(prev.get("asset_count", 0))) >= 20
                ):
                    title = f"Pets {target_year}"
                    log(f"=== Pet reel: '{title}' ({len(assets)} assets) ===")
                    res = build_reel(client, title, assets, opts, enc_name, enc_opts, reel_kind="pets", state=state)
                    if res:
                        _record(state_key, title, len(assets), res, year_closed=target_year < now.year)
            except Exception as exc:
                log(f"WARN: Pet reel skipped ({exc})")

    # 6. Couple / Family together reel (top 2 named people appearing together)
    if bool(opts.get("generate_together", True)) and not include_albums:
        target_year = now.year - 1 if now.month == 1 else now.year
        state_key = f"together:{target_year:04d}"
        prev = completed.get(state_key)
        if not (prev and prev.get("year_closed")):
            after = datetime(target_year, 1, 1, tzinfo=timezone.utc)
            before = datetime(target_year, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
            try:
                ranked_people: list[tuple[int, dict[str, Any]]] = []
                for person in client.list_people():
                    cnt = len(client.search_period(after, before, person_ids=[person["id"]]))
                    if cnt >= min_person_assets:
                        ranked_people.append((cnt, person))
                ranked_people.sort(key=lambda kv: -kv[0])
                if len(ranked_people) >= 2:
                    p1, p2 = ranked_people[0][1], ranked_people[1][1]
                    assets = client.search_period(after, before, person_ids=[p1["id"], p2["id"]])
                    if len(assets) >= 12 and not _at_limit() and (not prev or (len(assets) - int(prev.get("asset_count", 0))) >= 20):
                        title = f"{p1['name'].strip()} & {p2['name'].strip()} {target_year}"
                        log(f"=== Together reel: '{title}' ({len(assets)} assets) ===")
                        res = build_reel(client, title, assets, opts, enc_name, enc_opts, reel_kind="together", state=state)
                        if res:
                            _record(state_key, title, len(assets), res, year_closed=target_year < now.year)
            except Exception as exc:
                log(f"WARN: Together reel skipped ({exc})")

    # 7. Best Of Favourites (yearly)
    if bool(opts.get("generate_favourites", True)) and not include_albums:
        target_year = now.year - 1 if now.month == 1 else now.year
        state_key = f"favourites:{target_year:04d}"
        prev = completed.get(state_key)
        if not (prev and prev.get("year_closed")):
            after = datetime(target_year, 1, 1, tzinfo=timezone.utc)
            before = datetime(target_year, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
            assets = client.search_period(after, before, is_favorite=True)
            if len(assets) >= 12 and not _at_limit() and (not prev or (len(assets) - int(prev.get("asset_count", 0))) >= 15):
                title = f"Best of {target_year}"
                log(f"=== Favourites reel: '{title}' ({len(assets)} assets) ===")
                res = build_reel(client, title, assets, opts, enc_name, enc_opts, reel_kind="favourites", state=state)
                if res:
                    _record(state_key, title, len(assets), res, year_closed=target_year < now.year)

    # 8. Throwbacks ("On This Week" across previous years)
    if bool(opts.get("generate_throwbacks", True)) and not include_albums:
        iso_year, iso_week, _ = now.isocalendar()
        state_key = f"throwback:{iso_year:04d}-W{iso_week:02d}"
        if state_key not in completed:
            assets_all: list[dict[str, Any]] = []
            years_hit: set[int] = set()
            for dy in range(1, 11):
                try:
                    anchor = date(now.year - dy, now.month, min(now.day, calendar.monthrange(now.year - dy, now.month)[1]))
                except ValueError:
                    continue
                after = datetime(anchor.year, anchor.month, anchor.day, tzinfo=timezone.utc) - timedelta(days=4)
                before = datetime(anchor.year, anchor.month, anchor.day, 23, 59, 59, tzinfo=timezone.utc) + timedelta(days=4)
                found = client.search_period(after, before)
                if found:
                    years_hit.add(anchor.year)
                    assets_all.extend(found)
            if len(years_hit) >= 2 and len(assets_all) >= 12 and not _at_limit():
                title = f"{now.strftime('%b')} Throwbacks"
                log(f"=== Throwback reel: '{title}' ({len(assets_all)} assets across {len(years_hit)} years) ===")
                res = build_reel(client, title, assets_all, opts, enc_name, enc_opts, reel_kind="throwback", state=state)
                if res:
                    _record(state_key, title, len(assets_all), res)

    # 9. Smart themes (Beach & Sea, Food & Dining, Sunsets & Skies, Concerts & Nights Out)
    if bool(opts.get("generate_themes", True)) and not include_albums:
        target_year = now.year - 1 if now.month == 1 else now.year
        after = datetime(target_year, 1, 1, tzinfo=timezone.utc)
        before = datetime(target_year, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
        for slug, label, queries in THEME_QUERIES:
            state_key = f"theme:{slug}:{target_year:04d}"
            prev = completed.get(state_key)
            if prev and prev.get("year_closed"):
                continue
            try:
                seen: dict[str, dict[str, Any]] = {}
                for q in queries:
                    for a in client.search_smart(q, after, before, size=120):
                        seen[a["id"]] = a
                assets = list(seen.values())
                if len(assets) >= 15 and not _at_limit() and (not prev or (len(assets) - int(prev.get("asset_count", 0))) >= 25):
                    title = f"{label} {target_year}"
                    log(f"=== Theme reel: '{title}' ({len(assets)} assets) ===")
                    res = build_reel(client, title, assets, opts, enc_name, enc_opts, reel_kind="theme", state=state)
                    if res:
                        _record(state_key, title, len(assets), res, year_closed=target_year < now.year)
            except Exception as exc:
                log(f"WARN: Theme reel '{label}' skipped ({exc})")

    log(f"Pass complete ({jobs_run} reel(s) created).")


if __name__ == "__main__":
    opts_path = Path("/data/options.json")
    cfg = json.loads(opts_path.read_text(encoding="utf-8")) if opts_path.is_file() else {}
    run_pass(cfg)
