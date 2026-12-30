#!/usr/bin/env python3
"""Home Assistant Supervisor daemon entrypoint for Noodle Reels.

Reads /data/options.json, optionally runs an immediate pass (`run_on_start`),
then sleeps until `schedule_time` (HH:MM local time) each day.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, "/usr/local/bin")
import noodle_reels  # noqa: E402

OPTIONS_FILE = Path("/data/options.json")
STOP_REQUESTED = False


def handle_signal(signum: int, _frame) -> None:
    global STOP_REQUESTED
    noodle_reels.log(f"Received signal {signum}; shutting down cleanly.")
    STOP_REQUESTED = True


def load_options() -> dict:
    if OPTIONS_FILE.is_file():
        return json.loads(OPTIONS_FILE.read_text(encoding="utf-8"))
    return {}


def next_run_datetime(schedule_time: str, tz_name: str) -> datetime:
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("UTC")
    now = datetime.now(tz)
    hour_s, min_s = schedule_time.split(":")
    target = now.replace(hour=int(hour_s), minute=int(min_s), second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return target


def sleep_until(target: datetime) -> None:
    while not STOP_REQUESTED:
        now = datetime.now(target.tzinfo)
        remaining = (target - now).total_seconds()
        if remaining <= 0:
            return
        time.sleep(min(remaining, 30.0))


def main() -> None:
    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    opts = load_options()
    tz_name = str(opts.get("tz") or "UTC")
    os.environ["TZ"] = tz_name
    if hasattr(time, "tzset"):
        time.tzset()

    noodle_reels.log("Noodle Reels started.")

    if not str(opts.get("noodle_url") or "").strip() or not str(opts.get("api_key") or "").strip():
        noodle_reels.log(
            "WAITING: Set noodle_url and api_key in the app Configuration tab, then restart."
        )
        while not STOP_REQUESTED:
            time.sleep(15)
        return

    if bool(opts.get("run_on_start", False)):
        noodle_reels.log("run_on_start is enabled — running immediate pass.")
        try:
            noodle_reels.run_pass(opts)
        except Exception as exc:
            noodle_reels.log(f"ERROR during startup pass: {exc}")

    schedule_enabled = bool(opts.get("schedule_enabled", True))
    schedule_time = str(opts.get("schedule_time") or "03:00")

    if not schedule_enabled:
        noodle_reels.log("schedule_enabled is false; idling until stopped.")
        while not STOP_REQUESTED:
            time.sleep(30)
        return

    while not STOP_REQUESTED:
        opts = load_options()
        tz_name = str(opts.get("tz") or "UTC")
        schedule_time = str(opts.get("schedule_time") or "03:00")
        target = next_run_datetime(schedule_time, tz_name)
        noodle_reels.log(f"Next scheduled run at {target.strftime('%Y-%m-%d %H:%M %Z')}.")
        sleep_until(target)
        if STOP_REQUESTED:
            break
        try:
            noodle_reels.run_pass(opts)
        except Exception as exc:
            noodle_reels.log(f"ERROR during scheduled pass: {exc}")


if __name__ == "__main__":
    main()
