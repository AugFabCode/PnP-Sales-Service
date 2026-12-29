import os
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.catalog import parse_catalog,parse_price
from app.db import DB
from app.main import create_app

HEADER="Produktname;Artikelnummer;Preis;Beschreibung;Zusaetzliche_Informationen;URL\r\n"
LONG="Ausführliche Beschreibung für das Produkt. "*148+"Vollständiges Ende."
CSV=HEADER+f"Beispielartikel;0012;€7,80mit MwSt.€6,50ohne MwSt.;{LONG};Zusatzinformation;https://example.test/produkt\r\n"

class FormatTest(unittest.TestCase):
    def test_shop_export(self):
        p=parse_catalog(CSV.encode())[0]
        self.assertEqual((p["sku"],p["price_cents"],p["net_price_cents"],p["description"],p["url"]),("0012",780,650,LONG,"https://example.test/produkt"))
    def test_german_excel_variants(self):
        text="sep=;\r\nArtikelnummer;Produktname;Preis;Beschreibung;Zusätzliche Informationen;URL\r\n0012;Müllbeutel;1.234,56 €;Lange Beschreibung;Hinweise;https://example.test/item\r\n"
        for encoding in ("utf-8-sig","cp1252","utf-16"):
            p=parse_catalog(text.encode(encoding))[0]
            self.assertEqual((p["sku"],p["name"],p["price_cents"],p["net_price_cents"]),("0012","Müllbeutel",123456,None))
        p=parse_catalog('Produktname,Artikelnummer,Preis,Beschreibung,Zusaetzliche_Informationen\n"Artikel, groß",123,"7,80","Details; weitere Details",Info\n'.encode())[0]
        self.assertEqual((p["name"],p["price_cents"]),("Artikel, groß",780))
    def test_price_cases(self):
        for value,wanted in [
            ("12,90",(1290,None)),("12.90",(1290,None)),("€ 12,90",(1290,None)),("12,90 EUR",(1290,None)),
            ("€6,50 ohne MwSt. / €7,80 mit MwSt.",(780,650)),
            ("7,80 EUR brutto | 6,50 EUR netto",(780,650)),
            ("€0,00mit MwSt.€0,00ohne MwSt.",(0,0)),
            ("€ 39,90 inkl. MwSt. € 2,66 / 1 kg € 33,25 exkl. MwSt. € 2,22 / 1 kg",(3990,3325)),
            ("€ 6,30 inkl. MwSt. € 12,57 / 1 l € 5,25 exkl. MwSt. € 10,48 / 1 l",(630,525)),
            ("€ 5,25 exkl. MwSt. € 10,48 / 1 Stk. € 6,30 inkl. MwSt. € 12,57 / 1 Stk.",(630,525)),
            ("€ 12,00 inkl. MwSt. € 6,00 / 1 Pr. € 10,00 exkl. MwSt. € 5,00 / 1 Pr.",(1200,1000)),
            ("€ 12,00 inkl. MwSt. € 6,00 / 1 m € 10,00 exkl. MwSt. € 5,00 / 1 m",(1200,1000)),

        ]:self.assertEqual(parse_price(value),wanted,value)
        for value in ("6,50 ohne MwSt.","7,80 / 6,50","€6,50mit MwSt.€7,80ohne MwSt.","1.234","7,123","-1,00","7,80 USD","ab 7,80", "€ 10,00 inkl. MwSt. € 5,00 / 1 kg € 12,00 exkl. MwSt. € 6,00 / 1 kg", "€ 39,90 inkl. MwSt. € 2,66 € 33,25 exkl. MwSt. € 2,22", "€ 39,90 inkl. MwSt. € 2,66 / 1 kg € 33,25 exkl. MwSt. € 2,22 / 1 kg ab 5 Stück"):
            with self.subTest(value=value),self.assertRaises(ValueError):parse_price(value)
    def test_invalid_upload_rejected(self):
        for data in (CSV.replace("https://example.test/produkt","javascript:alert(1)"), CSV.replace("Beschreibung;Zusaetzliche_Informationen","Beschreibung;Beschreibung"), CSV.replace("€7,80mit MwSt.€6,50ohne MwSt.","€6,50ohne MwSt.")):
            with self.assertRaises(ValueError):parse_catalog(data.encode())
    def test_api_roundtrip_gross_order_and_long_voice(self):
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{"APP_ENV":"local","PHONE_PROVIDER":"demo","SIGNUP_TOKEN":"","OGA_BASE_URL":""}):
            url=os.getenv("TEST_DATABASE_URL") or "sqlite:///"+temp+"/sales.db"
            with TestClient(create_app(url)) as c:
                r=c.post("/api/register",json={"name":"Test","email":os.urandom(8).hex()+"@example.test","password":"testpasswd123"})
                h={"X-CSRF-Token":r.json()["csrf"]}
                def upload(text):
                    return c.post("/api/catalog/import",headers=h,files={"file":("shop.csv",text.encode(),"text/csv")})
                self.assertEqual(upload(CSV).json()["imported"],1)
                before=c.get("/api/dashboard").json()["products"]
                self.assertEqual(before[0]["description"],LONG)
                self.assertEqual(upload(CSV.replace("€7,80mit MwSt.€6,50ohne MwSt.","ab 7,80")).status_code,422)
                self.assertEqual(c.get("/api/dashboard").json()["products"],before)
                cid=c.post("/api/test-calls",headers=h).json()["id"]
                def chat(text):return c.post(f"/api/test-calls/{cid}/message",headers=h,json={"message":text}).json()["reply"]
                reply=chat("Produktbeschreibung 0012")
                while "weiterlesen" in reply:
                    self.assertLess(len(reply),3000)
                    reply=chat("weiterlesen")
                self.assertIn("Vollständiges Ende.",reply)
                self.assertIn("6,50 Euro ohne MwSt.",chat("Nettopreis"))
                self.assertIn("7,80 Euro inklusive MwSt.",chat("0012"))
                for text in ("2","Nein","Anna Huber","Hauptstraße 12, 1010 Wien","Nein","Bestellung bestätigen"):chat(text)
                self.assertEqual(c.get("/api/dashboard").json()["orders"][0]["total_cents"],1560)
    def test_upgrade_existing_database_preserves_catalog_and_order(self):
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{"APP_ENV":"local","PHONE_PROVIDER":"demo","SIGNUP_TOKEN":"","OGA_BASE_URL":""}):
            url=os.getenv("TEST_DATABASE_URL") or "sqlite:///"+temp+"/sales.db"
            db=DB(url)
            with TestClient(create_app(url)) as client:
                email=os.urandom(8).hex()+"@example.test"
                r=client.post("/api/register",json={"name":"Test","email":email,"password":"testpasswd123"})
                h={"X-CSRF-Token":r.json()["csrf"]}
                client.post("/api/catalog/import",headers=h,files={"file":("products.csv",(HEADER+"Test;001;2,00;Beschreibung;;\n").encode(),"text/csv")})
                cid=client.post("/api/test-calls",headers=h).json()["id"]
                for text in ("001","2","Nein","Anna Huber","Hauptstraße 12, 1010 Wien","Nein","Bestellung bestätigen"):
                    client.post(f"/api/test-calls/{cid}/message",headers=h,json={"message":text})
                dashboard=client.get("/api/dashboard").json()
                tid=dashboard["tenant"]["id"]
                self.assertEqual(dashboard["orders"][0]["total_cents"],400)
            # Simulate the original five-column schema. Database upgrade must be idempotent.
            with db.business(tid).tx(True) as c:
                c.execute("ALTER TABLE products DROP COLUMN net_price_cents")
                c.execute("ALTER TABLE products DROP COLUMN url")
            db.init();db.init()
            with db.business(tid).tx() as c:
                product=c.one("SELECT * FROM products WHERE sku=?",("001",))
                self.assertEqual((product["price_cents"],product["url"],product["net_price_cents"]),(200,"",None))
                self.assertEqual(c.one("SELECT total_cents FROM orders")["total_cents"],400)
