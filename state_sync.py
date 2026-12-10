#!/usr/bin/env python3
"""Import/export small public listing-ID state for a scheduled GitHub Actions runner."""
import json
import sqlite3
import sys
import time
from pathlib import Path

from scout import database


def restore(state: Path, db_path: Path) -> None:
    db = database(db_path)
    if state.exists():
        obj = json.loads(state.read_text(encoding="utf-8"))
        if obj.get("format") != "resell-scout-state-v1":
            raise ValueError("Unbekanntes State-Format")
        db.executemany("INSERT OR IGNORE INTO seen VALUES (?,?,?)",obj.get("seen",[]))
        db.executemany("INSERT OR IGNORE INTO alerts VALUES (?,?,?)",obj.get("alerts",[]))
    db.commit()
    db.close()


def export(state: Path, db_path: Path) -> None:
    with sqlite3.connect(db_path) as db:
        now = int(time.time())
        obj = {
            "format": "resell-scout-state-v1",
            "seen": db.execute("SELECT rule,item_id,seen_at FROM seen WHERE seen_at>? ORDER BY rule,item_id",(now-14*86400,)).fetchall(),
            "alerts": db.execute("SELECT rule,item_id,sent_at FROM alerts WHERE sent_at>? ORDER BY rule,item_id",(now-90*86400,)).fetchall(),
        }
    state.parent.mkdir(parents=True,exist_ok=True)
    state.write_text(json.dumps(obj,ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] not in {"restore","export"}:
        raise SystemExit("Nutzung: python3 state_sync.py restore|export state/seen.json /tmp/scout.sqlite")
    (restore if sys.argv[1] == "restore" else export)(Path(sys.argv[2]),Path(sys.argv[3]))
