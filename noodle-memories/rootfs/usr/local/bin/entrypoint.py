#!/usr/bin/env python3
"""Home Assistant entrypoint for Noodle Memories (immich-memories wrapper).

Runs as root briefly to:
- Read /data/options.json
- Manage persistent secrets in /data/.secrets.json (local NVMe)
- Symlink /home/immich/.immich-memories -> /data/immich-memories
- Ensure state and output directories exist for UID/GID 1000 (`immich`)
Then drops privileges to `immich` and execs `immich-memories ui --host 0.0.0.0`
so Supervisor signals (SIGTERM) reach the app directly.
"""

from __future__ import annotations

import json
import os
import pwd
import secrets
import shutil
import sys
from datetime import datetime
from pathlib import Path

OPTIONS_FILE = Path("/data/options.json")
SECRETS_FILE = Path("/data/.secrets.json")
STATE_DIR = Path("/data/immich-memories")
HOME_DIR = Path("/home/immich")
CONFIG_LINK = HOME_DIR / ".immich-memories"
APP_USER = "immich"


def log(msg: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] [noodle-memories-ha] {msg}", flush=True)


def load_options() -> dict:
    if OPTIONS_FILE.is_file():
        return json.loads(OPTIONS_FILE.read_text(encoding="utf-8"))
    return {}


def load_or_create_secrets() -> tuple[dict, bool]:
    data: dict = {}
    if SECRETS_FILE.is_file():
        try:
            data = json.loads(SECRETS_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            log("WARNING: /data/.secrets.json was unreadable; regenerating.")
            data = {}

    changed = False
    if not data.get("secret_key"):
        data["secret_key"] = secrets.token_hex(32)
        changed = True

    generated_password = False
    if not data.get("auth_password"):
        data["auth_password"] = secrets.token_urlsafe(18)
        changed = True
        generated_password = True

    if changed:
        SECRETS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SECRETS_FILE.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.chmod(SECRETS_FILE, 0o600)

    return data, generated_password


def safe_chown(path: Path, uid: int, gid: int) -> None:
    try:
        st = path.lstat()
        if st.st_uid != uid or st.st_gid != gid:
            os.chown(path, uid, gid)
    except OSError:
        # Network mounts (CIFS/NFS) may enforce fixed UID/GID; ignore gracefully.
        pass


def ensure_state_symlink(uid: int, gid: int) -> None:
    for sub in (STATE_DIR, STATE_DIR / "cache", STATE_DIR / "models" / "huggingface"):
        sub.mkdir(parents=True, exist_ok=True)
        safe_chown(sub, uid, gid)
    safe_chown(STATE_DIR / "models", uid, gid)

    HOME_DIR.mkdir(parents=True, exist_ok=True)
    if CONFIG_LINK.is_symlink():
        if CONFIG_LINK.resolve() != STATE_DIR.resolve():
            CONFIG_LINK.unlink()
            CONFIG_LINK.symlink_to(STATE_DIR)
    elif CONFIG_LINK.exists():
        # Migrate any files from the baked-in directory into /data once
        for item in CONFIG_LINK.iterdir():
            dest = STATE_DIR / item.name
            if not dest.exists():
                shutil.move(str(item), str(dest))
        shutil.rmtree(CONFIG_LINK)
        CONFIG_LINK.symlink_to(STATE_DIR)
    else:
        CONFIG_LINK.symlink_to(STATE_DIR)

    # Ensure ownership on existing state files (depth-limited to /data/immich-memories only)
    for root, dirs, files in os.walk(STATE_DIR):
        root_p = Path(root)
        safe_chown(root_p, uid, gid)
        for name in dirs:
            safe_chown(root_p / name, uid, gid)
        for name in files:
            safe_chown(root_p / name, uid, gid)


def main() -> None:
    opts = load_options()
    stored_secrets, generated_pw = load_or_create_secrets()

    pw = pwd.getpwnam(APP_USER)
    uid, gid = pw.pw_uid, pw.pw_gid

    ensure_state_symlink(uid, gid)

    output_dir = str(opts.get("output_location") or "/media/noodle-memories")
    music_dir = str(opts.get("music_folder") or "").strip()

    try:
        out_path = Path(output_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        safe_chown(out_path, uid, gid)
    except OSError as exc:
        log(f"WARNING: Could not prepare output_location '{output_dir}': {exc}")

    if music_dir:
        try:
            Path(music_dir).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            log(f"WARNING: Could not create music_folder '{music_dir}': {exc}")

    env = os.environ.copy()
    env["HOME"] = str(HOME_DIR)
    env["TZ"] = str(opts.get("tz") or "UTC")

    noodle_url = str(opts.get("noodle_url") or "").strip()
    api_key = str(opts.get("api_key") or "").strip()
    if noodle_url:
        env["IMMICH_URL"] = noodle_url
    else:
        log("WARNING: noodle_url is empty. Set it in the app Configuration tab.")
    if api_key:
        env["IMMICH_API_KEY"] = api_key

    auth_username = str(opts.get("auth_username") or "admin").strip() or "admin"
    auth_password = str(opts.get("auth_password") or "").strip()
    if not auth_password:
        auth_password = stored_secrets["auth_password"]
        if generated_pw:
            log("=" * 60)
            log("Generated initial admin login (saved in /data/.secrets.json):")
            log(f"  Username: {auth_username}")
            log(f"  Password: {auth_password}")
            log("=" * 60)

    env["IMMICH_MEMORIES_AUTH_USERNAME"] = auth_username
    env["IMMICH_MEMORIES_AUTH_PASSWORD"] = auth_password
    env["IMMICH_MEMORIES_SECRET_KEY"] = stored_secrets["secret_key"]
    env["IMMICH_MEMORIES_OUTPUT__DIRECTORY"] = output_dir
    env["IMMICH_MEMORIES_EDITORIAL__PREPARATION__DETECTOR_CACHE_DIR"] = str(
        STATE_DIR / "models" / "huggingface"
    )

    if music_dir:
        env["IMMICH_MEMORIES_AUDIO__LOCAL_MUSIC_DIR"] = music_dir

    schedule_enabled = bool(opts.get("schedule_enabled", False))
    env["IMMICH_MEMORIES_AUTOMATION__ENABLED"] = "true" if schedule_enabled else "false"
    env["IMMICH_MEMORIES_AUTOMATION__DAILY_AT"] = str(opts.get("schedule_daily_at") or "09:00")

    upload_to_immich = bool(opts.get("upload_to_immich", False))
    env["IMMICH_MEMORIES_AUTOMATION__UPLOAD_TO_IMMICH"] = "true" if upload_to_immich else "false"

    album_name = str(opts.get("output_album_name") or "").strip()
    if album_name:
        env["IMMICH_MEMORIES_AUTOMATION__ALBUM_NAME"] = album_name

    for item in opts.get("env_vars") or []:
        key = str(item.get("key") or "").strip()
        val = str(item.get("value") or "")
        if key:
            env[key] = val

    log(
        f"Starting Noodle Memories on port 8080 (host 22830) "
        f"[noodle_url={noodle_url or '<unset>'}, output={output_dir}, "
        f"schedule={schedule_enabled}@{env['IMMICH_MEMORIES_AUTOMATION__DAILY_AT']}]"
    )

    # Drop privileges to `immich` (UID/GID 1000) and replace process for clean signal handling
    os.initgroups(APP_USER, gid)
    os.setgid(gid)
    os.setuid(uid)
    os.execvpe("immich-memories", ["immich-memories", "ui", "--host", "0.0.0.0"], env)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log(f"ERROR: {exc}")
        sys.exit(1)
