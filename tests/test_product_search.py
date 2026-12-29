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

    def test_variant_speech_and_exact_article_code(self):
        r=self.match("Einmal rein machen. Klassik 15 Kilogramm.")
        self.assertTrue(r.missing_size)
        self.assertEqual([p["sku"] for p in r.candidates],["V21006"])
        extra=parse_catalog((CAT+"Reinmacher Color Gel 3 l\t21315\t12,75\t10,63\t\t\t\nReinmacher Color Pulver\tV21206\t19,95\t16,63\t\t\t\nReinmacher Chlorosan Waschmittelzusatz 12 kg\t21160\t10,00\t\t\t\t\n").encode())
        self.assertEqual({p["sku"] for p in lookup("Einmal Rheinmacher, Colour.",extra).candidates},{"21315","V21206"})
        self.assertFalse(lookup("21.015",extra).candidates)

class VariantExportTest(unittest.TestCase):
    def test_variant_export_order(self):
        catalog="Produktname;Artikelnummer;Preis;Beschreibung;Zusaetzliche_Informationen\n"+ "\n".join([
            "Test Waschmittel - 08-kg-10-wg;21001;€ 3,30 inkl. MwSt. € 4,12 / 1 kg € 2,75 exkl. MwSt. € 3,43 / 1 kg;800 g = 10 WG;",
            "Test Waschmittel - 15_kg_-_187_wg;21015;€ 39,90 inkl. MwSt. € 2,66 / 1 kg € 33,25 exkl. MwSt. € 2,22 / 1 kg;15 kg = ca. 187 Waschgänge;",
            "Test Waschmittel - 6-kg-75-wg;21006;€ 18,90 inkl. MwSt. € 3,15 / 1 kg € 15,75 exkl. MwSt. € 2,63 / 1 kg;6 kg = ca. 75 Waschgänge;",
        ])+"\n"
        rows=parse_catalog(catalog.encode())
        self.assertEqual([p["sku"] for p in lookup("Test Waschmittel 800 g",rows).candidates],["21001"])
        self.assertTrue(lookup("Test Waschmittel 8 kg",rows).missing_size)
        self.assertEqual([p["sku"] for p in lookup("Test Waschmittel 15 kg",rows).candidates],["21015"])
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{"APP_ENV":"local","PHONE_PROVIDER":"demo","SIGNUP_TOKEN":"","OGA_BASE_URL":""}):
            with TestClient(create_app(os.getenv("TEST_DATABASE_URL") or "sqlite:///"+temp+"/sales.db")) as c:
                r=c.post("/api/register",json={"name":"Test","email":os.urandom(8).hex()+"@example.test","password":"testpasswd123"})
                h={"X-CSRF-Token":r.json()["csrf"]}
                r=c.post("/api/catalog/import",headers=h,files={"file":("variants.csv",catalog.encode(),"text/csv")})
                self.assertEqual(r.json()["imported"],3)
                cid=c.post("/api/test-calls",headers=h).json()["id"]
                def chat(text):return c.post(f"/api/test-calls/{cid}/message",headers=h,json={"message":text}).json()
                self.assertIn("Mehrere passende Produkte",chat("Test Waschmittel")["reply"])
                r=chat("Welche Größe ist das?")
                for expected in ("800 g","6 kg","15 kg"):self.assertIn(expected,r["reply"])
                self.assertIn("21015",chat("15 kg")["reply"])
                self.assertIn("39,90 Euro",chat("Ja")["reply"])
                self.assertEqual(chat("2")["pending"][0]["price_cents"],3990)
                for text in ("Nein","Anna Huber","Hauptstraße 12, 1010 Wien","Nein","Bestellung bestätigen"):r=chat(text)
                self.assertIn("verbindlich",r["reply"])
                order=c.get("/api/dashboard").json()["orders"][0]
                self.assertEqual(order["items"][0]["sku"],"21015")
                self.assertEqual(order["total_cents"],7980)

class SpokenCheckoutTest(unittest.TestCase):
    def test_two_voice_checkouts_with_context(self):
        catalog="Produktname;Artikelnummer;Preis;Beschreibung;Zusaetzliche_Informationen\n"+ "\n".join([
            "Reinmacher Classic Alltemperaturwaschmittel - 08-kg-10-wg;21001;3,30;800 g = 10 WG;",
            "Reinmacher Classic Alltemperaturwaschmittel - 15_kg_-_187_wg;21015;39,90;15 kg = ca. 187 Waschgänge;",
            "Reinmacher Classic Alltemperaturwaschmittel - 6-kg-75-wg;21006;18,90;6 kg = ca. 75 Waschgänge;",
            "Reinmacher Color Pulver - 15-kg-133-wg;21215;40,00;15 kg = ca. 133 Waschgänge;",
            "Reinmacher Spezial Alltemperaturwaschmittel 15 kg;21150;45,00;Beispiel;",
        ])+"\n"
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{"APP_ENV":"local","PHONE_PROVIDER":"demo","SIGNUP_TOKEN":"","OGA_BASE_URL":""}):
            with TestClient(create_app(os.getenv("TEST_DATABASE_URL") or "sqlite:///"+temp+"/sales.db")) as c:
                r=c.post("/api/register",json={"name":"Test","email":os.urandom(8).hex()+"@example.test","password":"testpasswd123"})
                h={"X-CSRF-Token":r.json()["csrf"]}
                c.post("/api/settings",headers=h,json={"name":"Test","shipping_fee_cents":600,"free_shipping_from_cents":7000})
                r=c.post("/api/catalog/import",headers=h,files={"file":("variants.csv",catalog.encode(),"text/csv")})
                self.assertEqual(r.json()["imported"],5)
                cid=c.post("/api/test-calls",headers=h).json()["id"]
                def chat(text):return c.post(f"/api/test-calls/{cid}/message",headers=h,json={"message":text}).json()
                r=chat("Rainmacher Classic")
                self.assertIn("800 g, 10 Waschgänge",r["reply"])
                self.assertNotIn("08-kg",r["reply"])
                r=chat("Rehnmacher 15 Kilogramm")
                self.assertIn("21015",r["reply"])
                self.assertNotIn("21215",r["reply"])
                self.assertNotIn("21150",r["reply"])
                self.assertIn("Ja oder Nein",r["reply"])
                self.assertIn("39,90 Euro",chat("21.015")["reply"])
                self.assertIn("10 Stück",chat("Zehn Stück")["reply"])
                self.assertIn("Namen",chat("Das ist alles.")["reply"])
                chat("Anna Huber")
                self.assertIn("Postleitzahl 9020",chat("Musterstraße 18, 90, 20")["reply"])
                self.assertIn("Klagenfood",chat("Klagenfood")["reply"])
                for noise in ("What in them?","What in done?"):
                    r=chat(noise)
                    self.assertIn("Klagenfood",r["reply"])
                    self.assertNotIn("9020 What",r["reply"])
                    self.assertEqual(r["note_stage"],"address_confirmation")
                self.assertIn("Wie lautet der Ort",chat("Art Ende Erden.")["reply"])
                self.assertIn("9020 Klagenfurt",chat("Klagenfurt")["reply"])
                chat("Ja.")
                self.assertEqual(chat("Vor Tür 1 abstellen.")["note_stage"],"choice")
                r=chat("Ja, vor Tür 1 abstellen.")
                self.assertIn("Notiz: vor Tür 1 abstellen.",r["reply"])
                self.assertNotIn("abstellen..",r["reply"])
                self.assertIn("399,00 Euro",r["reply"])
                self.assertIn("richtige Name",chat("Nam-e Inden")["reply"])
                self.assertIn("Anna Muster",chat("Anna Muster")["reply"])
                self.assertIn("verbindlich",chat("Bestellung bestätigen.")["reply"])
                cid=c.post("/api/test-calls",headers=h).json()["id"]
                chat("Reinmacher Classic")
                self.assertIn("800 g",chat("21.001")["reply"])
                self.assertIn("Bitte nennen Sie eine Anzahl",chat("Ich hätte getraut.")["reply"])
                self.assertIn("800 g = 10 WG",chat("Ich hätte gerne eine Produktbeschreibung.")["reply"])
                self.assertIn("10 Stück",chat("Ich hätte gerne zehn Stück")["reply"])
                for text in ("Nein","Max Muster","Musterstraße 7, 90-20 Klagenfurt","Ja"):chat(text)
                r=chat("Am Briefkasten abstellen. Ja.")
                self.assertIn("Notiz: Am Briefkasten abstellen.",r["reply"])
                self.assertIn("Versandkosten: 6,00 Euro",r["reply"])
                self.assertIn("Gesamtbetrag: 39,00 Euro",r["reply"])
                chat("Bestellung bestätigen")
                orders=c.get("/api/dashboard").json()["orders"]
                by_sku={o["items"][0]["sku"]:o for o in orders}
                self.assertEqual(by_sku["21015"]["total_cents"],39900)
                self.assertEqual(by_sku["21001"]["total_cents"],3900)
                self.assertEqual(by_sku["21015"]["address"],"Musterstraße 18, 9020 Klagenfurt")
                self.assertEqual(by_sku["21015"]["customer_name"],"Anna Muster")
                self.assertIn("15_kg_-_187_wg",by_sku["21015"]["items"][0]["name"])

class SearchFlowTest(unittest.TestCase):
    def test_size_question_preserves_unconfirmed_and_selected_product(self):
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{"APP_ENV":"local","PHONE_PROVIDER":"demo","SIGNUP_TOKEN":"","OGA_BASE_URL":""}):
            with TestClient(create_app(os.getenv("TEST_DATABASE_URL") or "sqlite:///"+temp+"/sales.db")) as c:
                r=c.post("/api/register",json={"name":"Test","email":os.urandom(8).hex()+"@example.test","password":"testpasswd123"})
                h={"X-CSRF-Token":r.json()["csrf"]}
                catalog=CAT.replace("6 kg = ca. 75 Waschgänge. 15 kg = ca. 187 Waschgänge.","6 kg = ca. 75 Waschgänge. 800 g = 10 WG. 15 kg = ca. 187 Waschgänge. Dosierung 145 ml bei 4,5 kg Wäsche.")
                r=c.post("/api/catalog/import",headers=h,files={"file":("catalog.tsv",catalog.encode(),"text/tab-separated-values")})
                self.assertEqual(r.json()["imported"],6)
                cid=c.post("/api/test-calls",headers=h).json()["id"]
                def chat(text):return c.post(f"/api/test-calls/{cid}/message",headers=h,json={"message":text}).json()
                self.assertIn("Ja oder Nein",chat("Reinmacher Classic")["reply"])
                r=chat("Welche Größe ist das?")
                for expected in ("800 g","6 kg","15 kg","Sammelartikel","keine konkrete Variante"):
                    self.assertIn(expected,r["reply"])
                for forbidden in ("145 ml","4,5 kg","3,30 Euro"):
                    self.assertNotIn(forbidden,r["reply"])
                self.assertIsNone(r["pending"])
                self.assertIn("eindeutiger Preis",chat("Was kostet das?")["reply"])
                self.assertIn("Packungsgröße",chat("Ja")["reply"])
                self.assertIn("15 kg",chat("Welche Größen gibt es?")["reply"])
                self.assertIn("kein eigener Artikel",chat("15 kg")["reply"])
                self.assertIn("21015 ist nicht",chat("21.015")["reply"])
                # New product question must not silently refer to the old one.
                self.assertNotIn("Reinmacher Classic",chat("Beschreibung von Schokolade")["reply"])
                self.assertIn("55501",chat("Reinmacher Universal 15 Kilo")["reply"])
                self.assertIn("15 kg",chat("Wie groß ist das?")["reply"])
                self.assertIsNone(chat("2")["pending"]) # still awaiting confirmation
                self.assertIn("19,90 Euro",chat("Ja")["reply"])
                self.assertIn("15 kg",chat("Welche Größe hat das?")["reply"])
                self.assertEqual(chat("2")["pending"][0]["sku"],"55501")

    def test_size_followup_can_select_variant_without_confirming_parent(self):
        for has_variant in (False,True):
            with self.subTest(has_variant=has_variant),tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{"APP_ENV":"local","PHONE_PROVIDER":"demo","SIGNUP_TOKEN":"","OGA_BASE_URL":""}):
                with TestClient(create_app(os.getenv("TEST_DATABASE_URL") or "sqlite:///"+temp+"/sales.db")) as c:
                    r=c.post("/api/register",json={"name":"Test","email":os.urandom(8).hex()+"@example.test","password":"testpasswd123"})
                    h={"X-CSRF-Token":r.json()["csrf"]}
                    # Longer name ensures the family suggestion is unique for the initial query.
                    catalog=CAT+("Reinmacher Classic 15 kg\t21015\t42,00\t35,00\t\t\t\n" if has_variant else "")
                    c.post("/api/catalog/import",headers=h,files={"file":("catalog.tsv",catalog.encode(),"text/tab-separated-values")})
                    cid=c.post("/api/test-calls",headers=h).json()["id"]
                    def chat(text):return c.post(f"/api/test-calls/{cid}/message",headers=h,json={"message":text}).json()
                    self.assertIn("Ja oder Nein",chat("Reinmacher Classic Alltemperatur")["reply"])
                    self.assertIn("15 kg",chat("In welchen Größen gibt es das?")["reply"])
                    r=chat("15 Kilogramm")
                    self.assertIsNone(r["pending"])
                    if has_variant:
                        self.assertIn("21015",r["reply"])
                        self.assertIn("Ja oder Nein",r["reply"])
                        self.assertIn("42,00 Euro",chat("Ja")["reply"])
                        self.assertEqual(chat("1")["pending"][0]["sku"],"21015")
                    else:
                        self.assertIn("kein eigener Artikel",r["reply"])
                        self.assertIsNone(chat("21.015")["pending"])

    def test_variant_context_and_priced_row(self):
        for has_variant in (False,True):
            with self.subTest(has_variant=has_variant),tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{"APP_ENV":"local","PHONE_PROVIDER":"demo","SIGNUP_TOKEN":"","OGA_BASE_URL":""}):
                with TestClient(create_app(os.getenv("TEST_DATABASE_URL") or "sqlite:///"+temp+"/sales.db")) as c:
                    r=c.post("/api/register",json={"name":"Test","email":os.urandom(8).hex()+"@example.test","password":"testpasswd123"})
                    h={"X-CSRF-Token":r.json()["csrf"]}
                    # Synthetic size, SKU and price for positive-path tests only.
                    catalog=CAT+("Reinmacher Classic 15 kg\t21015\t42,00\t35,00\t\t\t\n" if has_variant else "")
                    r=c.post("/api/catalog/import",headers=h,files={"file":("catalog.tsv",catalog.encode(),"text/tab-separated-values")})
                    self.assertEqual(r.json()["imported"],6+has_variant)
                    cid=c.post("/api/test-calls",headers=h).json()["id"]
                    def chat(text):return c.post(f"/api/test-calls/{cid}/message",headers=h,json={"message":text}).json()
                    self.assertIn("Packungsgröße",chat("V21006")["reply"])
                    r=chat("15 Kilogramm")
                    self.assertIsNone(r["pending"])
                    if has_variant:
                        self.assertIn("21015",r["reply"])
                        self.assertIn("Ja oder Nein",r["reply"])
                        self.assertIn("42,00 Euro",chat("21.015")["reply"])
                        self.assertEqual(chat("1")["pending"][0]["sku"],"21015")
                    else:
                        self.assertIn("kein eigener Artikel",r["reply"])
                        self.assertIn("21015 ist nicht im importierten Sortiment",chat("21.015")["reply"])
                        self.assertIn("kein eigener Artikel",chat("15 kg")["reply"])
                        self.assertIsNone(chat("V21006")["pending"])
                        self.assertIn("9,90 Euro",chat("Reisstrohbesen 5-Naht mit Stiel lackiert")["reply"])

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
