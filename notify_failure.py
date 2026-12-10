#!/usr/bin/env python3
"""Send one push when a GitHub Actions scout run fails."""
import os
import re
from urllib.request import Request, urlopen

topic = os.environ.get("NTFY_TOPIC", "")
if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", topic):
    raise SystemExit("Push-Kanal fehlt; Fehlerbenachrichtigung nicht möglich")

run_url = os.environ["RUN_URL"]
if not run_url.startswith("https://github.com/"):
    raise SystemExit("Ungültiger GitHub-Lauf-Link")

request = Request(
    f"https://ntfy.sh/{topic}",
    data=(f"Der Vinted-Scout-Lauf ist fehlgeschlagen. Prüfe den Fehler: {run_url}").encode("utf-8"),
    method="POST",
    headers={"Content-Type": "text/plain; charset=utf-8", "Title": "Resell-Scout prüfen", "Priority": "4", "Click": run_url},
)
with urlopen(request, timeout=20) as response:
    if response.status != 200:
        raise SystemExit(f"Push-Dienst antwortete mit HTTP {response.status}")
