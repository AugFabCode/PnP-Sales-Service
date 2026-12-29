import os
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import create_app
from app.catalog import parse_catalog
from app.providers import twilio_signature

CAT="Produktname;Artikelnummer;Preis;Beschreibung;Zusaetzliche_Informationen\nKaffee;0012;12,90;Milde Röstung;Bio\nEspresso;E-1;15,50;Kräftig;Ganze Bohnen\n"

class SalesTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{"APP_ENV":"local","PHONE_PROVIDER":"demo","SIGNUP_TOKEN":"","OGA_BASE_URL":""})
        self.env.start()
        self.url=os.getenv("TEST_DATABASE_URL") or "sqlite:///"+self.temp.name+"/sales.db"
        self.app=create_app(self.url)
        self.a=TestClient(self.app);self.a.__enter__()
        self.b=TestClient(self.app);self.b.__enter__()
        self.h=self.register(self.a);self.hb=self.register(self.b)
    def tearDown(self):
        self.a.__exit__(None,None,None);self.b.__exit__(None,None,None)
        self.env.stop();self.temp.cleanup()
    def register(self,c):
        r=c.post("/api/register",json={"name":"Test","email":os.urandom(8).hex()+"@example.test","password":"testpasswd123"})
        self.assertEqual(r.status_code,200,r.text)
        return {"X-CSRF-Token":r.json()["csrf"]}
    def upload(self,raw=CAT,client=None,h=None):
        return (client or self.a).post("/api/catalog/import",headers=h or self.h,files={"file":("catalog.csv",raw.encode(),"text/csv")})
    def begin(self):
        self.cid=self.a.post("/api/test-calls",headers=self.h).json()["id"]
    def chat(self,m):
        r=self.a.post(f"/api/test-calls/{self.cid}/message",headers=self.h,json={"message":m})
        self.assertEqual(r.status_code,200,r.text);return r.json()
    def orders(self):return self.a.get("/api/dashboard").json()["orders"]
    def complete(self):
        for m in ("0012","zwei","Nein","Anna Huber","Hauptstraße 12, 1010 Wien","Nein"):self.chat(m)
    def test_description_and_additional_info(self):
        self.assertEqual(self.upload().status_code,200);self.begin()
        self.assertIn("Milde Röstung",self.chat("Welche Produktbeschreibung hat Kaffee?")["reply"])
        self.assertIn("Bio",self.chat("Zusätzliche Informationen")["reply"])
        self.assertNotIn("Bio",self.chat("Beschreibung von Schokolade")["reply"])
        self.assertIn("12,90 Euro",self.chat("Preis Kaffee")["reply"])
        self.assertEqual(self.orders(),[])
    def test_full_order_corrections_and_snapshot(self):
        self.upload();self.begin()
        for m in ("Artikelnummer null null eins zwei","2","Ja","Espresso","1","Nein","Anna Huber","Hauptstraße 12, 1010 Wien"):self.chat(m)
        self.assertEqual(self.chat("Bestellung bestätigen")["note_stage"],"choice")
        self.chat("Ja");r=self.chat("Bitte an der Tür klingeln.")
        self.assertIn("41,30 Euro",r["reply"]);self.assertIn("Bitte an der Tür klingeln.",r["reply"])
        self.chat("Name ändern");self.chat("Anna Müller")
        self.chat("Adresse ändern");self.chat("Bahnhofstraße 2, 6020 Innsbruck")
        self.assertFalse(self.orders());self.assertIn("verbindlich",self.chat("Bestellung bestätigen")["reply"])
        self.assertEqual(len(self.orders()),1)
        o=self.orders()[0]
        self.assertEqual((o["customer_name"],o["address"],o["total_cents"],o["notes"]),("Anna Müller","Bahnhofstraße 2, 6020 Innsbruck",4130,"Bitte an der Tür klingeln."))
        self.chat("Bestellung bestätigen");self.assertEqual(len(self.orders()),1)
        self.upload(CAT.replace("12,90","99,99"));self.assertEqual(self.orders()[0]["total_cents"],4130)
    def test_price_change_requires_confirmation(self):
        self.upload();self.begin();self.complete()
        self.upload(CAT.replace("12,90","13,00"))
        self.assertIn("aktualisiert",self.chat("Bestellung bestätigen")["reply"]);self.assertFalse(self.orders())
        self.chat("Bestellung bestätigen");self.assertEqual(self.orders()[0]["total_cents"],2600)
    def test_isolation_and_atomic_import(self):
        self.upload();self.assertEqual(self.b.get("/api/dashboard").json()["products"],[])
        self.assertEqual(self.upload(CAT+"Kaffee;0012;1;D;I\n").status_code,422)
        self.assertEqual(len(self.a.get("/api/dashboard").json()["products"]),2)
        self.begin();self.complete();self.chat("Bestellung bestätigen")
        o=self.orders()[0]
        self.assertEqual(self.b.put("/api/orders/"+o["id"]+"/status",headers=self.hb,json={"status":"shipped"}).status_code,404)
        self.assertNotIn("Anna Huber",self.b.get("/api/orders/export").text)
        self.assertIn("Anna Huber",self.a.get("/api/orders/export").text)
    def test_farewell_discards(self):
        self.upload();self.begin();self.complete()
        self.assertTrue(self.chat("Ich habe mich verwählt. Auf Wiedersehen!")["closed"])
        self.assertFalse(self.orders())
    def test_ambiguity_and_required_fields(self):
        self.upload(CAT+"Kaffee;0013;10;D;I\n");self.begin()
        self.assertIn("Mehrere",self.chat("Kaffee")["reply"])
        for m in ("0012","1","Nein"):self.chat(m)
        self.assertIn("Vor- und Nachnamen",self.chat("Bestellung bestätigen")["reply"])
        self.chat("Anna Huber")
        self.assertIn("Postleitzahl",self.chat("Wien")["reply"])
        self.assertFalse(self.orders())
    def test_voice_routes(self):
        self.upload();self.begin()
        with patch("app.main.oga_configured",return_value=True),patch("app.main.transcribe",return_value="Beschreibung Kaffee"),patch("app.main.speak",return_value=(b"RIFF","audio/wav")) as voice:
            r=self.a.post(f"/api/test-calls/{self.cid}/audio",headers=self.h,files={"file":("test.wav",b"fake","audio/wav")})
            self.assertIn("Milde Röstung",r.json()["reply"])
            self.a.post(f"/api/test-calls/{self.cid}/speak",headers=self.h)
            voice.assert_called_once_with(r.json()["reply"])

class PhoneTest(unittest.TestCase):
    def test_signed_callbacks_and_retry(self):
        token="test-token";account="AC"+"a"*32;number="+43123456789";base="https://sales.example.test"
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{"APP_ENV":"local","PHONE_PROVIDER":"twilio","PUBLIC_BASE_URL":base,"TWILIO_ACCOUNT_SID":account,"TWILIO_AUTH_TOKEN":token,"TWILIO_NUMBER_POOL":number,"SIGNUP_TOKEN":""}):
            with TestClient(create_app(os.getenv("TEST_DATABASE_URL") or "sqlite:///"+temp+"/phone.db")) as c:
                r=c.post("/api/register",json={"name":"Test","email":os.urandom(8).hex()+"@example.test","password":"testpasswd123"})
                h={"X-CSRF-Token":r.json()["csrf"]}
                assigned=c.post("/api/number/activate",headers=h).json()["number"]
                c.post("/api/catalog/import",headers=h,files={"file":("catalog.csv",CAT.encode(),"text/csv")})
                def callback(seq,speech=""):
                    params={"AccountSid":account,"CallSid":"CA"+"d"*32,"To":assigned,"From":"+436601234567","SpeechResult":speech}
                    path="/webhooks/twilio/voice?turn="+str(seq)
                    return c.post(path,data=params,headers={"X-Twilio-Signature":twilio_signature(base+path,params,token)})
                r=callback(0);self.assertEqual(r.status_code,200)
                for seq,m in enumerate(("Beschreibung Kaffee","0012","1","Nein","Anna Huber","Hauptstraße 12, 1010 Wien","Nein","Bestellung bestätigen"),1):
                    r=callback(seq,m);self.assertEqual(r.status_code,200,r.text)
                    if seq==1:self.assertIn("Milde Röstung",r.text)
                self.assertIn("verbindlich",r.text)
                self.assertEqual(callback(8,"Bestellung bestätigen").text,r.text)
                self.assertEqual(len(c.get("/api/dashboard").json()["orders"]),1)
