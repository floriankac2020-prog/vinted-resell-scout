import sqlite3
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from scout import CatalogParser, Item, comparable_items, cycle, eligible, evaluate, garment_kind, push_send, query_for, validate
from state_sync import export, restore


RULE = {"name": "Oxford", "search_url": "https://www.vinted.de/catalog?search_text=Oxford&price_to=45",
        "brand": "Polo Ralph Lauren", "model_terms": ["Oxford"], "max_buy": 45,
        "minimum_margin": 20, "asking_price_haircut": "0.10"}


def item(id, price, title="Polo Ralph Lauren Oxford Hemd Blau", brand="Polo Ralph Lauren", size="L"):
    return Item(str(id), title, brand, size, "Sehr gut", Decimal(str(price)), "EUR",
                f"https://www.vinted.de/items/{id}")


class TestScout(unittest.TestCase):
    def setUp(self):
        self.candidate = item(1, 25)
        self.pool = [item(2, 60), item(3, 65), item(4, 70), item(5, 75)]

    def test_margin_and_conservative_comparisons(self):
        result = evaluate(self.candidate, self.pool, RULE)
        self.assertEqual(result["estimate"], Decimal("54.00"))
        self.assertEqual(result["gross"], Decimal("29.00"))
        self.assertIsNone(evaluate(item(8, 35), self.pool, RULE))
        self.assertIsNotNone(evaluate(item(8, 34), self.pool, RULE))

    def test_bad_comps_do_not_count(self):
        bad = [item(9, 200, brand="U.S. Polo Assn."), item(10, 200, size="XS"),
               item(11, 200, title="Polo Ralph Lauren T-Shirt")]
        self.assertEqual(len(comparable_items(self.candidate,self.pool[:2] + bad,RULE)),2)
        self.assertIsNone(evaluate(self.candidate,self.pool[:2] + bad,RULE))

    def test_winter_jacket_comparisons_exclude_vests(self):
        rule = {**RULE, "brand": "The North Face", "model_terms": ["Nuptse", "700"],
                "exclude": ["weste", "vest", "bodywarmer"]}
        candidate = item(30, 60, "The North Face Nuptse 700 Winterjacke", brand="The North Face")
        pool = [item(31, 120, "The North Face Nuptse 700 Weste", brand="The North Face"),
                item(32, 130, "The North Face Nuptse 700 Jacket", brand="The North Face")]
        self.assertEqual(len(comparable_items(candidate, pool, rule)), 1)

    def test_brand_aliases_item_type_and_damage_filter(self):
        rule = {**RULE, "brand_aliases": ["Polo Ralph Lauren", "Ralph Lauren"],
                "model_terms": ["Oxford"], "item_type_any": ["hemd", "shirt"]}
        self.assertTrue(eligible(item(1, 25, brand="Ralph Lauren"), rule))
        self.assertFalse(eligible(item(2, 25, title="Polo Ralph Lauren Oxford Hemd mit Loch"), rule))
        self.assertFalse(eligible(item(3, 25, title="Polo Ralph Lauren Oxford Hose"), rule))
        alias_pool = [item(4, 60, brand="Ralph Lauren"), item(5, 65), item(6, 70)]
        self.assertEqual(len(comparable_items(self.candidate, alias_pool, rule)), 3)

    def test_brand_wide_clothing_categories_keep_prices_separate(self):
        polo = {**RULE, "model_terms": [], "item_type_any": ["poloshirt", "polo shirt"],
                "brand_aliases": ["Polo Ralph Lauren", "Ralph Lauren"],
                "exclude": ["rugby", "t-shirt"]}
        candidate = item(50, 20, title="Polo Ralph Lauren Poloshirt Blau")
        good = item(51, 65, title="Ralph Lauren Poloshirt Blau", brand="Ralph Lauren")
        bad = item(52, 140, title="Polo Ralph Lauren T-Shirt Blau")
        self.assertTrue(eligible(candidate, polo))
        self.assertEqual(comparable_items(candidate, [good, bad], polo), [good])
        hoodie = {**polo, "item_type_any": ["hoodie"]}
        self.assertFalse(eligible(candidate, hoodie))
        self.assertTrue(eligible(item(53, 25, title="Polo Ralph Lauren Hoodie Blau"), hoodie))
        self.assertFalse(eligible(item(54, 25, title="Polo Ralph Lauren Sweatshirt Blau"), hoodie))
        validate({"watches": [polo]})

    def test_broad_brand_watch_accepts_clothing_and_compares_same_kind(self):
        rule = {**RULE, "model_terms": [], "clothing_only": True,
                "brand_aliases": ["Polo Ralph Lauren", "Ralph Lauren"],
                "max_buy": 120, "asking_price_haircut": "0.20"}
        candidate = item(60, 25, title="Polo Ralph Lauren Hoodie Blau")
        good = [item(61, 65, title="Ralph Lauren Hoodie Blau", brand="Ralph Lauren"),
                item(62, 70, title="Polo Ralph Lauren Hoodie Blau"),
                item(63, 75, title="Polo Ralph Lauren Hoodie Blau")]
        other = [item(64, 170, title="Polo Ralph Lauren Jacke Blau"),
                 item(65, 160, title="Polo Ralph Lauren T-Shirt Blau")]
        self.assertTrue(eligible(candidate, rule))
        self.assertFalse(eligible(item(66, 20, title="Polo Ralph Lauren Ledertasche"), rule))
        self.assertEqual(comparable_items(candidate, good + other, rule), good)
        self.assertEqual(evaluate(candidate, good + other, rule)["gross"], Decimal("27.00"))
        validate({"watches": [rule]})
        self.assertEqual(garment_kind("The North Face Nuptse Winterjacke"), "jacket")
        self.assertEqual(garment_kind("Patagonia Synchilla Fleece Weste"), "vest")
        self.assertEqual(garment_kind("Polo Ralph Lauren Polo Blau"), "polo_shirt")
        self.assertEqual(garment_kind("Polo Ralph Lauren Polo Jacke"), "jacket")

    def test_sold_prices_override_asking_prices_and_set_buy_ceiling(self):
        rule = {**RULE, "sold_comps": [
            {"price": str(price), "size": "L", "condition": "Sehr gut",
             "sold_at": date.today().isoformat(), "source_url": f"https://www.ebay.de/itm/{i}"}
            for i, price in enumerate((80, 85, 90), 1)], "sold_price_haircut": "0.10"}
        result = evaluate(self.candidate, self.pool, rule)
        self.assertEqual(result["price_basis"], "sold")
        self.assertEqual(result["estimate"], Decimal("72.00"))
        self.assertEqual(result["max_buy_for_piece"], Decimal("52.00"))
        self.assertIsNone(evaluate(item(8, 53), self.pool, rule))
        stale = {**rule, "sold_comps": [{**x, "sold_at": "2020-01-01"} for x in rule["sold_comps"]]}
        self.assertEqual(evaluate(self.candidate, self.pool, stale)["price_basis"], "asking")

    def test_search_url_checks_and_comparison_unbounds_price(self):
        url=query_for(RULE["search_url"],comparable=True)
        self.assertNotIn("price_to",url)
        self.assertIn("order=newest_first",url)
        with self.assertRaises(ValueError):
            query_for("https://other.example/catalog?search_text=x",comparable=True)
        validate({"watches":[RULE]})

    def test_normal_search_page_label_extracts_euro_price(self):
        parser=CatalogParser()
        parser.feed('<a data-testid="product-item-id-123--overlay-link" href="/items/123-oxford?referrer=catalog">'
                    '<span hidden>,,Polo Ralph Lauren Oxford Hemd, marke: Ralph Lauren, zustand: Sehr gut, '
                    'größe: M, 29.00 €, 31.95 €</span></a>')
        self.assertEqual(len(parser.items),1)
        self.assertEqual(parser.items[0].price,Decimal("29.00"))
        self.assertEqual(parser.items[0].url,"https://www.vinted.de/items/123-oxford")

    def test_new_listing_only_notifies_once_after_baseline(self):
        db=sqlite3.connect(":memory:")
        db.executescript("CREATE TABLE seen(rule TEXT,item_id TEXT,seen_at INTEGER,PRIMARY KEY(rule,item_id));"
                         "CREATE TABLE alerts(rule TEXT,item_id TEXT,sent_at INTEGER,PRIMARY KEY(rule,item_id));")
        newest=[self.candidate]
        def provider(_url,*,comparable):return self.pool if comparable else newest
        sent=[]
        def send(_topic,message,_url):sent.append(message)
        config={"watches":[RULE],"push_topic":"resell_examplelongrandomtopic"}
        self.assertEqual(cycle(config,db,live=True,provider=provider,send=send),0)
        newest.append(item(6,25))
        self.assertEqual(cycle(config,db,live=True,provider=provider,send=send),1)
        self.assertEqual(cycle(config,db,live=True,provider=provider,send=send),0)
        self.assertEqual(len(sent),1)
        self.assertIn("Angebot: https://www.vinted.de/items/6",sent[0])

    def test_phone_push_uses_clickable_listing_link(self):
        class FakeResponse(BytesIO):
            def __enter__(self): return self
            def __exit__(self, *_): self.close()
        topic="resell_longprivateexampletopic"
        def fake_open(request,timeout):
            self.assertEqual(request.full_url,"https://ntfy.sh/"+topic)
            self.assertEqual(request.get_method(),"POST")
            self.assertEqual(request.get_header("Click"),"https://www.vinted.de/items/6")
            self.assertIn("Kandidat",request.data.decode())
            return FakeResponse(('{'+'"topic":"'+topic+'","event":"message"}').encode())
        with patch("scout.urlopen",fake_open):
            push_send(topic,"Kandidat: Oxford","https://www.vinted.de/items/6")

    def test_scheduled_runner_keeps_seen_and_alerts(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)/"state.json"
            first=Path(tmp)/"first.sqlite"
            second=Path(tmp)/"second.sqlite"
            restore(state,first)
            with sqlite3.connect(first) as db:
                import time
                now=int(time.time())
                db.execute("INSERT INTO seen VALUES (?,?,?)",("Oxford","123",now))
                db.execute("INSERT INTO alerts VALUES (?,?,?)",("Oxford","123",now))
            export(state,first)
            restore(state,second)
            with sqlite3.connect(second) as db:
                self.assertEqual(db.execute("SELECT item_id FROM seen").fetchone()[0],"123")
                self.assertEqual(db.execute("SELECT item_id FROM alerts").fetchone()[0],"123")


    def test_all_new_candidates_are_evaluated_in_one_scan(self):
        db=sqlite3.connect(":memory:")
        db.executescript("CREATE TABLE seen(rule TEXT,item_id TEXT,seen_at INTEGER,PRIMARY KEY(rule,item_id));"
                         "CREATE TABLE alerts(rule TEXT,item_id TEXT,sent_at INTEGER,PRIMARY KEY(rule,item_id));")
        db.execute("INSERT INTO seen VALUES (?,?,?)", ("Oxford", "baseline", 0))
        newest=[item(i, 25) for i in range(100, 112)]
        sent=[]
        def provider(_url, *, comparable):
            return self.pool if comparable else newest
        def send(_topic, _message, url):
            sent.append(url)
        config={"watches":[RULE], "push_topic":"resell_examplelongrandomtopic",
                "max_candidates_per_cycle":8}
        self.assertEqual(cycle(config, db, live=True, provider=provider, send=send), 12)
        self.assertEqual(len(sent), 12)
        self.assertEqual(cycle(config, db, live=True, provider=provider, send=send), 0)

if __name__ == "__main__": unittest.main()

