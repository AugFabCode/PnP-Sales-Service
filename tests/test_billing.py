import csv
import io
import os
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.billing import bill, minimum_message
from app.db import DB
from app.main import create_app

CAT="Produktname;Artikelnummer;Preis;Beschreibung;Zusaetzliche_Informationen\nBesen;0012;10,00;Holz;\nTuch;0023;0,01;Stoff;\n"
RULES={"minimum_order_cents":0,"shipping_fee_cents":600,"free_shipping_from_cents":7000,"delivery_info":"Die Zustellung erfolgt mit unserem hauseigenen Zustelldienst bzw. mit der Post."}

class BillingUnitTest(unittest.TestCase):
    def test_exact_threshold(self):
        for subtotal,shipping in ((6999,600),(7000,0),(7001,0)):
            quote=bill([{"quantity":1,"price_cents":subtotal}],RULES)
            self.assertEqual((quote["subtotal_cents"],quote["shipping_cents"],quote["total_cents"]),(subtotal,shipping,subtotal+shipping))
        self.assertEqual(bill([{"quantity":1,"price_cents":5}],RULES|{"free_shipping_from_cents":None})["shipping_cents"],600)
        self.assertEqual(bill([{"quantity":1,"price_cents":5}],RULES|{"free_shipping_from_cents":0})["shipping_cents"],0)
        self.assertIsNotNone(minimum_message(bill([{"quantity":1,"price_cents":999}],RULES|{"minimum_order_cents":1000})))
        self.assertIsNone(minimum_message(bill([{"quantity":1,"price_cents":1000}],RULES|{"minimum_order_cents":1000})))

class BillingFlowTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{"APP_ENV":"local","PHONE_PROVIDER":"demo","SIGNUP_TOKEN":"","OGA_BASE_URL":""});self.env.start()
        self.url=os.getenv("TEST_DATABASE_URL") or "sqlite:///"+self.temp.name+"/sales.db"
        self.app=create_app(self.url)
        self.c=TestClient(self.app);self.c.__enter__()
        self.h=self.register(self.c)
        self.c.post("/api/catalog/import",headers=self.h,files={"file":("catalog.csv",CAT.encode(),"text/csv")})
        self.settings(**RULES)
    def tearDown(self):
        self.c.__exit__(None,None,None);self.env.stop();self.temp.cleanup()
    def register(self,c):
        r=c.post("/api/register",json={"name":"Test","email":os.urandom(8).hex()+"@example.test","password":"testpasswd123"})
        self.assertEqual(r.status_code,200);return {"X-CSRF-Token":r.json()["csrf"]}
    def settings(self,**settings):
        r=self.c.post("/api/settings",headers=self.h,json={"name":"Test"}|settings)
        self.assertEqual(r.status_code,200,r.text)
    def begin(self,qty):
        self.cid=self.c.post("/api/test-calls",headers=self.h).json()["id"]
        self.chat("0012");self.chat(str(qty))
    def chat(self,message):
        r=self.c.post(f"/api/test-calls/{self.cid}/message",headers=self.h,json={"message":message})
        self.assertEqual(r.status_code,200,r.text);return r.json()
    def checkout(self):
        r=self.chat("Nein")
        self.assertIn("Namen",r["reply"])
        for m in ("Anna Huber","Hauptstraße 12, 1010 Wien","Nein"):r=self.chat(m)
        return r["reply"]
    def orders(self):return self.c.get("/api/dashboard").json()["orders"]
    def test_shipping_and_snapshot_export(self):
        self.begin(6)
        r=self.chat("Versand und Lieferung?")
        self.assertIn("70,00 Euro",r["reply"]);self.assertIn("6,00 Euro",r["reply"]);self.assertIn("Post",r["reply"])
        summary=self.checkout()
        self.assertIn("Warenwert: 60,00 Euro",summary)
        self.assertIn("Versandkosten: 6,00 Euro",summary)
        self.assertIn("Gesamtbetrag: 66,00 Euro",summary)
        self.chat("Bestellung bestätigen")
        o=self.orders()[0]
        self.assertEqual((o["subtotal_cents"],o["shipping_cents"],o["total_cents"]),(6000,600,6600))
        self.settings(shipping_fee_cents=700)
        self.assertEqual(self.orders()[0]["total_cents"],6600)
        row=next(csv.DictReader(io.StringIO(self.c.get("/api/orders/export").text.lstrip("\ufeff")),delimiter=";"))
        self.assertEqual((row["Warenwert_Bestellung_EUR"],row["Versandkosten_Bestellung_EUR"],row["Endbetrag_Bestellung_EUR"]),("60.00","6.00","66.00"))
    def test_minimum_blocks_and_free_shipping_inclusive(self):
        self.settings(minimum_order_cents=7000)
        self.begin(6)
        r=self.chat("Nein")
        self.assertIn("Mindestbestellwert",r["reply"]);self.assertIn("10,00 Euro",r["reply"]);self.assertFalse(self.orders())
        self.chat("Bestellung bestätigen");self.assertFalse(self.orders())
        self.chat("0012");self.chat("1")
        summary=self.checkout()
        self.assertIn("Versandkosten: 0,00 Euro",summary);self.assertIn("Gesamtbetrag: 70,00 Euro",summary)
        self.chat("Bestellung bestätigen")
        self.assertEqual((self.orders()[0]["subtotal_cents"],self.orders()[0]["shipping_cents"],self.orders()[0]["total_cents"]),(7000,0,7000))
    def test_policy_change_requires_new_confirmation(self):
        self.begin(6);self.checkout()
        self.settings(shipping_fee_cents=800)
        r=self.chat("Bestellung bestätigen")
        self.assertIn("aktualisiert",r["reply"]);self.assertIn("68,00 Euro",r["reply"]);self.assertFalse(self.orders())
        self.settings(minimum_order_cents=6100)
        r=self.chat("Bestellung bestätigen")
        self.assertIn("Mindestbestellwert",r["reply"]);self.assertFalse(self.orders())
        self.chat("0012");self.chat("1")
        r=self.chat("Nein")
        self.assertEqual(r["note_stage"],"confirmation");self.assertIn("70,00 Euro",r["reply"])
        self.chat("Bestellung bestätigen")
        self.assertEqual(self.orders()[0]["total_cents"],7000)
    def test_tenant_isolation_validation_and_name_only(self):
        self.settings()
        t=self.c.get("/api/dashboard").json()["tenant"]
        self.assertEqual(t["shipping_fee_cents"],600)
        self.assertEqual(self.c.post("/api/settings",headers=self.h,json={"name":"Test","minimum_order_cents":-1}).status_code,422)
        self.assertEqual(self.c.post("/api/settings",headers=self.h,json={"name":"Test","shipping_fee_cents":1.5}).status_code,422)
        with TestClient(self.app) as other:
            self.register(other)
            t=other.get("/api/dashboard").json()["tenant"]
            self.assertEqual((t["minimum_order_cents"],t["shipping_fee_cents"],t["free_shipping_from_cents"]),(0,0,None))

class BillingMigrationTest(unittest.TestCase):
    def test_existing_database_no_retroactive_shipping(self):
        # A temporary SQLite database simulates the prior schemas without
        # touching any persistent workspace or PostgreSQL CI tenant.
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{"APP_ENV":"local","PHONE_PROVIDER":"demo","SIGNUP_TOKEN":"","OGA_BASE_URL":""}):
            url="sqlite:///"+temp+"/sales.db";db=DB(url)
            with TestClient(create_app(url)) as c:
                r=c.post("/api/register",json={"name":"Test","email":"migration@example.test","password":"testpasswd123"})
                h={"X-CSRF-Token":r.json()["csrf"]}
                c.post("/api/catalog/import",headers=h,files={"file":("catalog.csv",CAT.encode(),"text/csv")})
                cid=c.post("/api/test-calls",headers=h).json()["id"]
                for text in ("0012","1","Nein","Anna Huber","Hauptstraße 12, 1010 Wien","Nein","Bestellung bestätigen"):
                    c.post(f"/api/test-calls/{cid}/message",headers=h,json={"message":text})
                old=c.get("/api/dashboard").json()
                self.assertEqual(old["orders"][0]["total_cents"],1000)
                tid=old["tenant"]["id"]
            with db.tx(True) as c:
                for column in ("minimum_order_cents","shipping_fee_cents","free_shipping_from_cents","delivery_info"):
                    c.execute("ALTER TABLE tenants DROP COLUMN "+column)
            with db.business(tid).tx(True) as c:
                for column in ("subtotal_cents","shipping_cents","minimum_order_cents","free_shipping_from_cents"):
                    c.execute("ALTER TABLE orders DROP COLUMN "+column)
            db.init();db.init()
            with db.business(tid).tx() as c:
                order=c.one("SELECT * FROM orders")
                self.assertEqual((order["subtotal_cents"],order["shipping_cents"],order["total_cents"]),(1000,0,1000))
