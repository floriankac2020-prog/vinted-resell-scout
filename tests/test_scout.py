import sqlite3
import tempfile
import unittest
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from scout import CatalogParser, Item, comparable_items, cycle, evaluate, push_send, query_for, validate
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


if __name__ == "__main__": unittest.main()
