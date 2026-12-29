import os
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.catalog import parse_catalog
from app.main import create_app
from app.search import lookup

CAT="Produktname\tArtikelnummer\tPreis / Brutto\tNetto (optional)\tBeschreibung\tZusätzliche Informationen\tURL\n"+"\n".join([
"Reinmacher Classic Alltemperaturwaschmittel\tV21006\t€ 3,30\t€ 2,75\t6 kg = ca. 75 Waschgänge. 15 kg = ca. 187 Waschgänge.\t\thttps://example.test/waschmittel",
"Reisstrohbesen 4-Naht mit Stiel\t66951\t€ 6,90\t€ 5,75\tBeispielbeschreibung\t\t",
"Reisstrohbesen 5-Naht mit Stiel lackiert\t66953\t€ 9,90\t€ 8,25\tBeispielbeschreibung\t\t",
"Reinmacher Universal 15 kg\t55501\t€ 19,90\t€ 16,58\tBeispielbeschreibung\t\t",
"Reinmacher Universal 5 kg\t55502\t€ 9,90\t€ 8,25\tBeispielbeschreibung\t\t",
"Handfeger\t15\t€ 1,20\t€ 1,00\t\t\t",
])+"\n"

class SearchTest(unittest.TestCase):
    def setUp(self):
        self.products=parse_catalog(CAT.encode())
    def match(self,query):return lookup(query,self.products)
    def test_speech_partial_and_typo(self):
        r=self.match("Ich hätte bitte gerne Reinmacher-Klassik.")
        self.assertEqual([p["sku"] for p in r.candidates],["V21006"]);self.assertTrue(r.approximate)
        r=self.match("Reis, Stroh, Besen,")
        self.assertEqual({p["sku"] for p in r.candidates},{"66951","66953"})
        r=self.match("Reis, Stroh, Besen, 5 Naht mit Stil lackiert.")
        self.assertEqual([p["sku"] for p in r.candidates],["66953"]);self.assertTrue(r.approximate)
        self.assertFalse(self.match("Reisstrohbesen 3 Naht").candidates)
        self.assertFalse(self.match("Artikelnummer 66952").candidates)
    def test_size_not_quantity_or_sku(self):
        r=self.match("Reinmacher Classic 15 Kilo")
        self.assertTrue(r.missing_size);self.assertEqual([p["sku"] for p in r.candidates],["V21006"])
        r=self.match("Reinmacher Universal 15 Kilo")
        self.assertFalse(r.missing_size);self.assertEqual([p["sku"] for p in r.candidates],["55501"])
        self.assertTrue(self.match("Reinmacher Universal 10 Kilo").missing_size)
        self.assertEqual(self.match("Artikelnummer 66953").candidates[0]["sku"],"66953")

class SearchFlowTest(unittest.TestCase):
    def test_real_transcript_and_binding_order(self):
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{"APP_ENV":"local","PHONE_PROVIDER":"demo","SIGNUP_TOKEN":"","OGA_BASE_URL":""}):
            with TestClient(create_app(os.getenv("TEST_DATABASE_URL") or "sqlite:///"+temp+"/sales.db")) as c:
                r=c.post("/api/register",json={"name":"Test","email":os.urandom(8).hex()+"@example.test","password":"testpasswd123"})
                h={"X-CSRF-Token":r.json()["csrf"]}
                r=c.post("/api/catalog/import",headers=h,files={"file":("catalog.tsv",CAT.encode(),"text/tab-separated-values")})
                self.assertEqual(r.json()["imported"],6)
                cid=c.post("/api/test-calls",headers=h).json()["id"]
                def chat(text):return c.post(f"/api/test-calls/{cid}/message",headers=h,json={"message":text}).json()
                self.assertIn("V21006",chat("Ich hätte bitte gerne Reinmacher-Klassik.")["reply"])
                self.assertIsNone(chat("2")["pending"])
                self.assertIn("kein eigener Artikel",chat("Reinmacher Classic 15 Kilo")["reply"])
                self.assertIsNone(chat("V21006")["pending"])
                r=chat("Reis, Stroh, Besen,")
                self.assertIn("66951",r["reply"]);self.assertIn("66953",r["reply"])
                self.assertIsNone(chat("5")["pending"])
                r=chat("Reis, Stroh, Besen, 5 Naht mit Stil lackiert.")
                self.assertIn("66953",r["reply"]);self.assertIn("Ja oder Nein",r["reply"]);self.assertIsNone(r["pending"])
                self.assertIn("9,90 Euro",chat("Ja")["reply"])
                self.assertEqual(chat("2")["pending"][0]["sku"],"66953")
                for t in ("Nein","Anna Huber","Hauptstraße 12, 1010 Wien","Nein","Bestellung bestätigen"):r=chat(t)
                self.assertIn("verbindlich",r["reply"])
                order=c.get("/api/dashboard").json()["orders"][0]
                self.assertEqual(order["total_cents"],1980)
                self.assertEqual(order["items"][0]["sku"],"66953")
