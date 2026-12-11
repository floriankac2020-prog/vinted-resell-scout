#!/usr/bin/env python3
"""Run one rotating scout batch with persistent state on a Linux server."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

from state_sync import restore


ROOT = Path(__file__).resolve().parent
STATE = Path(os.environ.get("SCOUT_STATE_DIR", "/var/lib/resell-scout"))
COOLDOWN_SECONDS = 60 * 60
ERROR_NOTICE_SECONDS = 60 * 60


def atomic_text(path: Path, value: str) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(value, encoding="utf-8")
    temporary.replace(path)


def push_failure(reason: str) -> None:
    topic = os.environ.get("NTFY_TOPIC", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", topic):
        print("NTFY_TOPIC fehlt; Fehler-Push nicht möglich", file=sys.stderr)
        return
    now = int(time.time())
    notice_path = STATE / "last_error_notice"
    previous = int(notice_path.read_text() or "0") if notice_path.exists() else 0
    if now - previous < ERROR_NOTICE_SECONDS:
        return
    message = "Resell-Scout auf dem Server braucht Prüfung: " + reason[:400]
    request = Request(
        f"https://ntfy.sh/{topic}", data=message.encode("utf-8"), method="POST",
        headers={"Content-Type": "text/plain; charset=utf-8", "Title": "Resell-Scout Fehler", "Priority": "4"},
    )
    try:
        with urlopen(request, timeout=20) as response:
            payload = json.load(response)
        if payload.get("event") != "message" or payload.get("topic") != topic:
            raise RuntimeError("ntfy hat die Nachricht nicht bestätigt")
        atomic_text(notice_path, str(now))
    except Exception as exc:
        print(f"Fehler-Push fehlgeschlagen: {exc}", file=sys.stderr)


def main() -> int:
    STATE.mkdir(parents=True, exist_ok=True)
    db_path = STATE / "scout.sqlite"
    if not db_path.exists():
        restore(ROOT / "state" / "seen.json", db_path)

    now = int(time.time())
    cooldown_path = STATE / "blocked_until"
    blocked_until = int(cooldown_path.read_text() or "0") if cooldown_path.exists() else 0
    if now < blocked_until:
        print(f"Vinted-Abruf pausiert bis {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(blocked_until))}")
        return 0

    counter_path = STATE / "run_number"
    run_number = int(counter_path.read_text() or "0") + 1 if counter_path.exists() else 1
    atomic_text(counter_path, str(run_number))
    env = os.environ.copy()
    env["GITHUB_RUN_NUMBER"] = str(run_number)
    env.setdefault("SCOUT_BATCH_SIZE", "1")
    try:
        result = subprocess.run(
            [sys.executable, str(ROOT / "scout.py"), "--config", str(ROOT / "config.example.json"),
             "--db", str(db_path), "--once"],
            cwd=ROOT, env=env, text=True, capture_output=True, timeout=240, check=False,
        )
        output = (result.stdout + result.stderr).strip()
        if output:
            print(output)
        if result.returncode == 0:
            atomic_text(STATE / "last_success", str(int(time.time())))
            return 0
        reason = output.splitlines()[-1] if output else f"Prozess endete mit Code {result.returncode}"
        if "HTTP 429" in output or "HTTP 403" in output or "HTTP 401" in output:
            atomic_text(cooldown_path, str(int(time.time()) + COOLDOWN_SECONDS))
        push_failure(reason)
        return result.returncode or 1
    except subprocess.TimeoutExpired:
        push_failure("Suchlauf hat das Zeitlimit von vier Minuten überschritten")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
