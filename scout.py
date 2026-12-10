#!/usr/bin/env python3
"""Resell Scout: monitor saved Vinted searches, rank comparable asking prices, alert by phone push.

The catalog endpoint is undocumented. This program never logs in, buys, sends messages to
sellers, evades access controls, or retries a blocked request. Use only where permitted.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlparse
from urllib.request import Request, urlopen

LOG = logging.getLogger("scout")
UA = "ResellScout/0.1 (personal listing monitor)"
BAD_WORDS = ("fake", "replica", "replika", "fälsch", "nachmach", "dupe", "1:1", "inspired", "inspiriert")
STOP_WORDS = {"the", "and", "von", "mit", "für", "das", "ein", "eine", "polo", "ralph", "lauren", "herren", "damen", "men", "women", "original"}


def money(value: object) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def text(value: object) -> str:
    return str(value or "").casefold().strip()


def words(value: object) -> set[str]:
    return {w for w in re.findall(r"[\wäöüß]+", text(value)) if len(w) >= 3 and w not in STOP_WORDS}


@dataclass(frozen=True)
class Item:
    id: str
    title: str
    brand: str
    size: str
    condition: str
    price: Decimal
    currency: str
    url: str


def parse_euro(value: str) -> Decimal:
    value = value.strip()
    return money(value.replace(".", "").replace(",", ".") if "," in value else value)


class CatalogParser(HTMLParser):
    """Read the product links and their accessible labels from the normal catalog page."""
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[Item] = []
        self.active: dict | None = None
        self.depth = 0

    def handle_starttag(self, tag: str, attributes: list[tuple[str, str | None]]) -> None:
        attrs = dict(attributes)
        match = re.fullmatch(r"product-item-id-(\d+)--overlay-link", attrs.get("data-testid") or "")
        if self.active is None and tag == "a" and match:
            self.active = {"id": match.group(1), "href": attrs.get("href", ""), "parts": []}
            self.depth = 1
        elif self.active is not None and tag not in {"br", "img", "input", "source", "meta"}:
            self.depth += 1

    def handle_data(self, data: str) -> None:
        if self.active is not None:
            self.active["parts"].append(data)

    def handle_endtag(self, tag: str) -> None:
        if self.active is None or tag in {"br", "img", "input", "source", "meta"}:
            return
        self.depth -= 1
        if self.depth:
            return
        raw = "".join(self.active["parts"])
        href = self.active["href"]
        pattern = r"(?P<title>.*), marke: (?P<brand>.*?), zustand: (?P<condition>.*?), größe: (?P<size>.*?), (?P<price>[\d.,]+)\s*€"
        match = re.search(pattern, raw, flags=re.IGNORECASE | re.DOTALL)
        if match and href.startswith("/items/"):
            try:
                self.items.append(Item(self.active["id"], match["title"].lstrip(", ").strip(),
                                       match["brand"].strip(), match["size"].strip(),
                                       match["condition"].strip(), parse_euro(match["price"]), "EUR",
                                       "https://www.vinted.de"+href.split("?",1)[0]))
            except ArithmeticError:
                pass
        self.active = None


def query_for(url: str, *, comparable: bool, per_page: int = 96) -> str:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.netloc != "www.vinted.de" or parsed.path.rstrip("/") != "/catalog":
        raise ValueError("Nur https://www.vinted.de/catalog?... als Suche verwenden")
    pairs = [(k, v) for k, v in parse_qsl(parsed.query) if k not in {"order", "page", "per_page", "time", "search_id"}]
    if comparable:
        pairs = [(k, v) for k, v in pairs if k not in {"price_to", "price_from"}]
    pairs.extend([("order", "newest_first"), ("per_page", str(per_page)), ("page", "1")])
    return "https://www.vinted.de/catalog?" + urlencode(pairs)


def fetch_items(url: str, *, comparable: bool = False) -> list[Item]:
    request = Request(query_for(url, comparable=comparable), headers={"Accept": "text/html", "User-Agent": UA})
    try:
        with urlopen(request, timeout=20) as response:
            if "html" not in response.headers.get("Content-Type", ""):
                raise RuntimeError("Vinted lieferte keine Suchseite; Abruf gestoppt")
            html = response.read(8_000_001)
            if len(html) > 8_000_000:
                raise RuntimeError("Vinted-Suchseite ist unerwartet groß; Abruf gestoppt")
    except HTTPError as exc:
        if exc.code in (401, 403, 429):
            raise RuntimeError(f"Vinted antwortete mit HTTP {exc.code}; Abruf gestoppt, keine Umgehung") from exc
        raise RuntimeError(f"Vinted antwortete mit HTTP {exc.code}") from exc
    except (URLError, TimeoutError) as exc:
        raise RuntimeError(f"Vinted momentan nicht erreichbar: {exc}") from exc
    parser = CatalogParser()
    parser.feed(html.decode("utf-8", "replace"))
    if not parser.items:
        raise RuntimeError("Keine auslesbaren Angebote auf der Vinted-Suchseite; Layout oder Suchfilter prüfen")
    return parser.items


def eligible(item: Item, rule: dict) -> bool:
    title = text(item.title)
    return (text(item.brand) == text(rule["brand"])
            and all(text(term) in title for term in rule.get("model_terms", []))
            and not any(bad in title for bad in BAD_WORDS + tuple(text(x) for x in rule.get("exclude", [])))
            and (not rule.get("sizes") or text(item.size) in {text(x) for x in rule["sizes"]})
            and item.price <= money(rule["max_buy"])
            and item.currency == "EUR")


def comparable_items(candidate: Item, pool: list[Item], rule: dict) -> list[Item]:
    base = words(candidate.title)
    chosen = []
    for other in pool:
        if other.id == candidate.id or other.price <= 0 or other.currency != "EUR":
            continue
        if text(other.brand) != text(candidate.brand) or text(other.size) != text(candidate.size):
            continue
        if candidate.condition and other.condition and text(candidate.condition) != text(other.condition):
            continue
        if not all(text(term) in text(other.title) for term in rule.get("model_terms", [])):
            continue
        if any(bad in text(other.title) for bad in BAD_WORDS + tuple(text(x) for x in rule.get("exclude", []))):
            continue
        other_words = words(other.title)
        overlap = len(base & other_words) / max(1, len(base | other_words))
        if overlap < float(rule.get("min_title_overlap", 0.35)):
            continue
        chosen.append(other)
    return chosen


def evaluate(candidate: Item, pool: list[Item], rule: dict) -> dict | None:
    comps = comparable_items(candidate, pool, rule)
    if len(comps) < 3:
        return None
    prices = sorted(item.price for item in comps)
    # Lower quartile of asking prices: less optimistic than median, but still not realized sales.
    quartile = prices[(len(prices) - 1) // 4]
    haircut = Decimal(str(rule.get("asking_price_haircut", "0.10")))
    estimate = money(quartile * (Decimal("1") - haircut))
    gross = estimate - candidate.price
    if gross < money(rule.get("minimum_margin", 20)):
        return None
    extra = money(rule.get("estimated_other_costs", 0))
    return {"candidate": candidate, "comps": comps, "quartile": quartile,
            "estimate": estimate, "gross": gross, "after_estimated_costs": gross - extra}


def push_send(topic: str, message: str, item_url: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", topic or ""):
        raise RuntimeError("Push-Kanal fehlt oder ist ungültig (16–64 Zeichen aus Buchstaben, Zahlen, _ oder -)")
    if not item_url.startswith("https://www.vinted.de/items/"):
        raise RuntimeError("Ungültiger Link zur Push-Meldung")
    request = Request(f"https://ntfy.sh/{topic}", data=message.encode("utf-8"), method="POST",
                      headers={"Content-Type": "text/plain; charset=utf-8", "Title": "Resell-Kandidat",
                               "Priority": "4", "Click": item_url})
    with urlopen(request, timeout=20) as response:
        payload = json.load(response)
        if payload.get("event") != "message" or payload.get("topic") != topic:
            raise RuntimeError("Push-Dienst hat die Nachricht nicht bestätigt")


def alert_text(rule: dict, result: dict) -> str:
    c: Item = result["candidate"]
    refs = sorted(result["comps"], key=lambda x: x.price)[:3]
    return (f"🔔 Resell-Kandidat: {rule['name']}\n{c.title}\n{c.brand} · {c.size} · {c.condition}\n"
            f"Kaufpreis: {c.price:.2f} €\nVorsichtige Verkaufsschätzung: {result['estimate']:.2f} €\n"
            f"Geschätzter Preisabstand: {result['gross']:.2f} €\n"
            f"Nach hinterlegten Zusatzkosten: {result['after_estimated_costs']:.2f} €\n"
            f"Basis: {len(result['comps'])} ähnliche AKTIVE Angebote, unteres Preisviertel {result['quartile']:.2f} € minus Abschlag."
            f"\nVergleiche: " + " | ".join(f"{x.price:.2f} € {x.url}" for x in refs)
            + f"\nAngebot: {c.url}\n⚠️ Echtheit ungeprüft; Verkaufspreise und Gewinn nicht garantiert. Kauf selbst prüfen.")


def database(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE IF NOT EXISTS seen (rule TEXT NOT NULL, item_id TEXT NOT NULL, seen_at INTEGER NOT NULL, PRIMARY KEY(rule,item_id))")
    db.execute("CREATE TABLE IF NOT EXISTS alerts (rule TEXT NOT NULL, item_id TEXT NOT NULL, sent_at INTEGER NOT NULL, PRIMARY KEY(rule,item_id))")
    db.commit()
    return db


def cycle(config: dict, db: sqlite3.Connection, *, live: bool, notify_existing: bool = False,
          provider=fetch_items, send=push_send) -> int:
    alerts = 0
    successful_watches = 0
    for rule in config["watches"]:
        name, url = rule["name"], rule["search_url"]
        first_run = not db.execute("SELECT 1 FROM seen WHERE rule=? LIMIT 1", (name,)).fetchone()
        try:
            newest = provider(url, comparable=False)
            fresh = [x for x in newest if eligible(x, rule) and not db.execute(
                "SELECT 1 FROM seen WHERE rule=? AND item_id=?", (name,x.id)).fetchone()]
            # First run builds the baseline. This avoids notifying for yesterday's listings.
            if first_run and not notify_existing:
                LOG.info("%s: first scan, marked %d existing listings as seen", name, len(newest))
                fresh = []
            if fresh:
                comps_pool = provider(url, comparable=True)
                for item in fresh[:int(config.get("max_candidates_per_cycle", 8))]:
                    result = evaluate(item, comps_pool, rule)
                    if not result:
                        continue
                    if db.execute("SELECT 1 FROM alerts WHERE rule=? AND item_id=?",(name,item.id)).fetchone():
                        continue
                    message = alert_text(rule, result)
                    if live:
                        send(os.getenv("NTFY_TOPIC") or config.get("push_topic", ""), message, item.url)
                        db.execute("INSERT OR IGNORE INTO alerts VALUES (?,?,?)", (name,item.id,int(time.time())))
                        db.commit()  # Avoid a duplicate notification if a later candidate fails.
                    else:
                        print("\n" + message + "\n")
                    alerts += 1
            # Seen IDs are committed only after the comparison and notifications succeeded.
            limited = {x.id for x in fresh[int(config.get("max_candidates_per_cycle", 8)):]} 
            for item in newest:
                if item.id in limited:
                    continue
                db.execute("INSERT OR IGNORE INTO seen VALUES (?,?,?)", (name,item.id,int(time.time())))
            db.commit()
            successful_watches += 1
            LOG.info("%s: %d listings, %d new candidates",name,len(newest),len(fresh))
        except Exception as exc:
            db.rollback()
            LOG.error("%s: %s", name, exc)
            if "HTTP 401" in str(exc) or "HTTP 403" in str(exc) or "HTTP 429" in str(exc):
                raise
    if not successful_watches:
        raise RuntimeError("Alle Vinted-Suchen sind fehlgeschlagen; Scout nicht aktiv")
    return alerts


def validate(config: dict) -> None:
    if not isinstance(config.get("watches"), list) or not config["watches"]:
        raise ValueError("config.json benötigt mindestens eine Suche")
    names = set()
    for rule in config["watches"]:
        name = rule["name"]
        if name in names: raise ValueError("Suchnamen müssen eindeutig sein")
        names.add(name)
        query_for(rule["search_url"], comparable=False)
        if not rule.get("brand") or not rule.get("model_terms"):
            raise ValueError(f"{name}: Marke und model_terms fehlen")
        if money(rule["max_buy"]) <= 0 or money(rule.get("minimum_margin", 20)) < 20:
            raise ValueError(f"{name}: max_buy muss positiv und minimum_margin mindestens 20 sein")


def main() -> None:
    parser = argparse.ArgumentParser(description="Scout für neue Resell-Kandidaten")
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--db", default="scout.sqlite")
    parser.add_argument("--once", action="store_true", help="Einmal abfragen und beenden")
    parser.add_argument("--dry-run", action="store_true", help="Treffer ausgeben statt Telegram senden")
    parser.add_argument("--notify-existing", action="store_true", help="Beim ersten Lauf auch bereits gelistete Treffer prüfen")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    validate(config)
    if os.getenv("VINTED_ACCESS_ALLOWED") != "1":
        parser.error("VINTED_ACCESS_ALLOWED=1 fehlt. Vinted-Abruf nur mit zulässigem Zugang aktivieren; siehe README.")
    if not args.dry_run and not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", os.getenv("NTFY_TOPIC") or config.get("push_topic", "")):
        parser.error("Gültiger Push-Kanal fehlt (NTFY_TOPIC oder push_topic in config.json); alternativ --dry-run")
    with database(Path(args.db)) as db:
        while True:
            try:
                cycle(config, db, live=not args.dry_run, notify_existing=args.notify_existing)
            except RuntimeError as exc:
                LOG.error("Abruf angehalten: %s",exc)
                raise SystemExit(1) from exc
            if args.once: return
            time.sleep(max(180,int(config.get("interval_seconds",300))))


if __name__ == "__main__":
    main()
