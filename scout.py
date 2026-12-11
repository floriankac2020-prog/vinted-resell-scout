#!/usr/bin/env python3
"""Resell Scout: monitor saved Vinted searches and alert on conservative price gaps.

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
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlparse
from urllib.request import Request, urlopen

LOG = logging.getLogger("scout")
UA = "ResellScout/0.1 (personal listing monitor)"
BAD_WORDS = ("fake", "replica", "replika", "fälsch", "nachmach", "dupe", "1:1", "inspired", "inspiriert")
DEFECT_WORDS = re.compile(r"\b(?:loch|löcher|fleck\w*|riss|risse|repariert|kaputt|pilling|hole|holes|stain\w*|tear\w*|tache\w*|trou\w*|réparé\w*)\b", re.IGNORECASE)
STOP_WORDS = {"the", "and", "von", "mit", "für", "das", "ein", "eine", "polo", "ralph", "lauren", "carhartt", "wip", "patagonia", "north", "face", "herren", "damen", "men", "women", "original"}
GARMENT_KINDS = (
    ("vest", r"\b(?:weste|vest|gilet|bodywarmer)\b"),
    ("fleece", r"\b(?:fleece|polaire|synchilla)\b"),
    ("jacket", r"\b(?:jacke|jacket|veste|mantel|coat|parka|doudoune|puffer|winterjacke|windbreaker)\b"),
    ("hoodie", r"\b(?:hoodie|kapuzenpullover|kapuzenjacke)\b"),
    ("sweatshirt", r"\b(?:sweatshirt|sweater|sweat)\b"),
    ("polo_shirt", r"\b(?:poloshirt|polo-shirt|polo shirt)\b"),
    ("t_shirt", r"\b(?:t-shirt|tee|tshirt)\b"),
    ("shirt", r"\b(?:hemd|hemden|chemise|shirt|oxford|rugby)\b"),
    ("knitwear", r"\b(?:pullover|strickpullover|strickjacke|cardigan|knitwear|pull)\b"),
    ("shorts", r"\b(?:shorts|bermuda|kurze hose)\b"),
    ("trousers", r"\b(?:hose|hosen|pants|trousers|jeans|chino|cargo|pantalon)\b"),
    ("dress", r"\b(?:kleid|dress|robe)\b"),
    ("skirt", r"\b(?:rock|skirt|jupe)\b"),
)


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


def brand_matches(item: Item, rule: dict) -> bool:
    return text(item.brand) in {text(name) for name in rule.get("brand_aliases", [rule["brand"]])}


def has_item_type(title: str, term: str) -> bool:
    # A plain substring would mistake "shirt" for "sweatshirt" and "vest" for "vestiaire".
    return bool(re.search(r"(?<!\w)" + re.escape(text(term)) + r"(?!\w)", title))


def garment_kind(title: str) -> str | None:
    """Keep broad brand searches from pricing one kind of clothing as another."""
    title = text(title)
    without_brand = re.sub(r"\b(?:polo ralph lauren|ralph lauren)\b", " ", title)
    if re.search(r"\bpolo\b", without_brand):
        return "polo_shirt"
    for kind, pattern in GARMENT_KINDS:
        if re.search(pattern, title):
            return kind
    return None


def title_matches(item: Item, rule: dict) -> bool:
    title = text(item.title)
    return (all(text(term) in title for term in rule.get("model_terms", []))
            and (not rule.get("clothing_only") or garment_kind(title) is not None)
            and (not rule.get("item_type_any") or any(has_item_type(title, term) for term in rule["item_type_any"]))
            and not DEFECT_WORDS.search(title)
            and not any(bad in title for bad in BAD_WORDS + tuple(text(x) for x in rule.get("exclude", []))))


def eligible(item: Item, rule: dict) -> bool:
    return (brand_matches(item, rule) and title_matches(item, rule)
            and (not rule.get("sizes") or text(item.size) in {text(x) for x in rule["sizes"]})
            and item.price <= money(rule["max_buy"])
            and item.currency == "EUR")


def comparable_items(candidate: Item, pool: list[Item], rule: dict) -> list[Item]:
    base = words(candidate.title)
    candidate_kind = garment_kind(candidate.title) if rule.get("clothing_only") else None
    chosen = []
    for other in pool:
        if other.id == candidate.id or other.price <= 0 or other.currency != "EUR":
            continue
        if not brand_matches(other, rule) or text(other.size) != text(candidate.size):
            continue
        if candidate.condition and other.condition and text(candidate.condition) != text(other.condition):
            continue
        if not title_matches(other, rule):
            continue
        if candidate_kind and garment_kind(other.title) != candidate_kind:
            continue
        other_words = words(other.title)
        overlap = len(base & other_words) / max(1, len(base | other_words))
        if overlap < float(rule.get("min_title_overlap", 0.35)):
            continue
        chosen.append(other)
    return chosen


def sold_references(candidate: Item, rule: dict) -> list[dict]:
    today = date.today()
    return [ref for ref in rule.get("sold_comps", [])
            if text(ref["size"]) == text(candidate.size)
            and text(ref["condition"]) == text(candidate.condition)
            and 0 <= (today - date.fromisoformat(ref["sold_at"])).days <= 90]


def evaluate(candidate: Item, pool: list[Item], rule: dict) -> dict | None:
    comps = comparable_items(candidate, pool, rule)
    sold = sold_references(candidate, rule)
    if len(sold) >= 3:
        prices = sorted(money(ref["price"]) for ref in sold)
        basis = "sold"
        haircut = Decimal(str(rule.get("sold_price_haircut", "0.10")))
    elif len(comps) >= 3:
        prices = sorted(item.price for item in comps)
        basis = "asking"
        haircut = Decimal(str(rule.get("asking_price_haircut", "0.20")))
    else:
        return None
    quartile = prices[(len(prices) - 1) // 4]
    estimate = money(quartile * (Decimal("1") - haircut))
    ceiling = estimate - money(rule.get("minimum_margin", 20))
    if candidate.price > ceiling:
        return None
    gross = estimate - candidate.price
    extra = money(rule.get("estimated_other_costs", 0))
    return {"candidate": candidate, "comps": comps, "quartile": quartile,
            "sold_comps": sold, "price_basis": basis, "haircut": haircut,
            "max_buy_for_piece": ceiling, "estimate": estimate, "gross": gross,
            "after_estimated_costs": gross - extra}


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
    if result["price_basis"] == "sold":
        basis = (f"Basis: {len(result['sold_comps'])} hinterlegte Verkaufspreise derselben Größe und desselben Zustands "
                 f"aus den letzten 90 Tagen; unteres Preisviertel {result['quartile']:.2f} € minus Abschlag.")
        comparisons = " | ".join(f"{money(x['price']):.2f} € {x['source_url']}" for x in
                                 sorted(result["sold_comps"], key=lambda x: money(x["price"]))[:3])
    else:
        basis = (f"Basis: {len(result['comps'])} ähnliche AKTIVE Angebote, unteres Preisviertel "
                 f"{result['quartile']:.2f} € minus Abschlag. Keine belegten Verkaufspreise hinterlegt.")
        comparisons = " | ".join(f"{x.price:.2f} € {x.url}" for x in refs)
    return (f"🔔 Resell-Kandidat: {rule['name']}\n{c.title}\n{c.brand} · {c.size} · {c.condition}\n"
            f"Kaufpreis: {c.price:.2f} €\nVorsichtige Verkaufsschätzung: {result['estimate']:.2f} €\n"
            f"Maximaler Kaufpreis für {money(rule.get('minimum_margin', 20)):.2f} € Abstand: "
            f"{result['max_buy_for_piece']:.2f} €\n"
            f"Geschätzter Preisabstand: {result['gross']:.2f} €\n"
            f"Nach hinterlegten Zusatzkosten: {result['after_estimated_costs']:.2f} €\n"
            f"{basis}\nVergleiche: {comparisons}"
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
    cache: dict[tuple[str, bool], list[Item]] = {}
    def get_items(url: str, *, comparable: bool) -> list[Item]:
        key = (url, comparable)
        if key not in cache:
            cache[key] = provider(url, comparable=comparable)
        return cache[key]
    for rule in config["watches"]:
        name, url = rule["name"], rule["search_url"]
        first_run = not db.execute("SELECT 1 FROM seen WHERE rule=? LIMIT 1", (name,)).fetchone()
        try:
            newest = get_items(url, comparable=False)
            fresh = [x for x in newest if eligible(x, rule) and not db.execute(
                "SELECT 1 FROM seen WHERE rule=? AND item_id=?", (name,x.id)).fetchone()]
            # First run builds the baseline. This avoids notifying for yesterday's listings.
            if first_run and not notify_existing:
                LOG.info("%s: first scan, marked %d existing listings as seen", name, len(newest))
                fresh = []
            watch_alerts = 0
            if fresh:
                comps_pool = get_items(url, comparable=True)
                for item in fresh:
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
                    watch_alerts += 1
            # Mark listings seen only after every new candidate was evaluated.
            for item in newest:
                db.execute("INSERT OR IGNORE INTO seen VALUES (?,?,?)", (name,item.id,int(time.time())))
            db.commit()
            successful_watches += 1
            LOG.info("%s: %d listings, %d new candidates evaluated, %d alerts sent", name, len(newest), len(fresh), watch_alerts)
        except Exception as exc:
            db.rollback()
            LOG.error("%s: %s", name, exc)
            if "HTTP 401" in str(exc) or "HTTP 403" in str(exc) or "HTTP 429" in str(exc):
                raise
    if not successful_watches:
        raise RuntimeError("Alle Vinted-Suchen sind fehlgeschlagen; Scout nicht aktiv")
    return alerts


def select_watches(watches: list[dict], batch_size: int, run_number: int) -> list[dict]:
    """Spread searches across runs so one run never requests all categories."""
    if batch_size < 1 or run_number < 1:
        raise ValueError("Batch size and run number must be positive")
    groups = (len(watches) + batch_size - 1) // batch_size
    group = (run_number - 1) % groups
    return [watch for index, watch in enumerate(watches) if index % groups == group]


def validate(config: dict) -> None:
    if not isinstance(config.get("watches"), list) or not config["watches"]:
        raise ValueError("config.json benötigt mindestens eine Suche")
    names = set()
    for rule in config["watches"]:
        name = rule["name"]
        if name in names: raise ValueError("Suchnamen müssen eindeutig sein")
        names.add(name)
        query_for(rule["search_url"], comparable=False)
        if not rule.get("brand") or not (rule.get("model_terms") or rule.get("item_type_any") or rule.get("clothing_only")):
            raise ValueError(f"{name}: Marke sowie Modell oder Kleidungssuche fehlen")
        if not rule.get("brand_aliases", [rule["brand"]]) or any(not text(x) for x in rule.get("brand_aliases", [rule["brand"]])):
            raise ValueError(f"{name}: brand_aliases enthält leere Werte")
        if money(rule["max_buy"]) <= 0 or money(rule.get("minimum_margin", 20)) < 20:
            raise ValueError(f"{name}: max_buy muss positiv und minimum_margin mindestens 20 sein")
        if not 0 <= float(rule.get("min_title_overlap", 0.35)) <= 1:
            raise ValueError(f"{name}: min_title_overlap muss zwischen 0 und 1 liegen")
        for field in ("asking_price_haircut", "sold_price_haircut"):
            if not 0 <= Decimal(str(rule.get(field, "0.20"))) < 1:
                raise ValueError(f"{name}: {field} muss zwischen 0 und 1 liegen")
        for ref in rule.get("sold_comps", []):
            if money(ref["price"]) <= 0 or not ref.get("size") or not ref.get("condition"):
                raise ValueError(f"{name}: Verkaufsbeleg benötigt Preis, Größe und Zustand")
            date.fromisoformat(ref["sold_at"])
            if not ref.get("source_url", "").startswith(("https://www.ebay.de/", "https://www.ebay.com/")):
                raise ValueError(f"{name}: Verkaufsbeleg benötigt einen eBay-Quelllink")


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
    batch_size = int(os.getenv("SCOUT_BATCH_SIZE", str(len(config["watches"]))))
    run_number = int(os.getenv("GITHUB_RUN_NUMBER", "1"))
    total_watches = len(config["watches"])
    config = {**config, "watches": select_watches(config["watches"], batch_size, run_number)}
    LOG.info("Prüfe %d von %d Suchprofilen in diesem Lauf", len(config["watches"]), total_watches)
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

