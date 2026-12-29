import os
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.address import capture_address, empty_address, postal_city, parse_address, valid_address
from app.main import create_app

class AddressParserTest(unittest.TestCase):
    def test_grouped_and_spoken_digits(self):
        for text in ("9020","9.020","90.20","9, 0, 2, 0","9 0 2 0","neun null zwei null","PLZ 9020"):
            self.assertEqual(postal_city(text),("9020",None),text)
        self.assertEqual(postal_city("01067 Dresden"),("01067","Dresden"))
        for text in ("9.2020","902","902000","9,2020"):
            self.assertEqual(postal_city(text),(None,None),text)
    def test_full_and_partial_address(self):
        self.assertEqual(parse_address("Musterstraße 10.90.20 Beispielstadt"),{"street":"Musterstraße 10","postal_code":"9020","city":"Beispielstadt"})
        self.assertEqual(parse_address("Straße des 17. Juni 10, 1010 Wien")["street"],"Straße des 17. Juni 10")
        self.assertTrue(valid_address("Musterstraße 10/2/5, 1010 Wien"))
        self.assertFalse(valid_address("Musterstraße 10, 9.2020 Beispielstadt"))
        draft=capture_address(empty_address(),"Musterstraße 10")
        self.assertEqual(draft,{"street":"Musterstraße 10","postal_code":"","city":""})
        capture_address(draft,"9, 0, 2, 0")
        self.assertEqual(draft,{"street":"Musterstraße 10","postal_code":"9020","city":""})
        capture_address(draft,"Klagenfurt")
        self.assertEqual(draft["city"],"Klagenfurt")
    def test_no_city_or_postal_guess(self):
        draft=capture_address(empty_address(),"Musterstraße 10.9.2020 Beispielstadt")
        self.assertEqual(draft,{"street":"Musterstraße 10","postal_code":"","city":""})
        capture_address(draft,"PLZ 9020")
        self.assertEqual(draft["street"],"Musterstraße 10")
        self.assertEqual(draft["postal_code"],"9020")
        self.assertEqual(draft["city"],"")
        capture_address(draft,"Bestellung bestätigen")
        self.assertEqual(draft["city"],"")

class AddressFlowTest(unittest.TestCase):
    def test_address_confirmation_and_correction_preserves_order(self):
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{"APP_ENV":"local","PHONE_PROVIDER":"demo","SIGNUP_TOKEN":"","OGA_BASE_URL":""}):
            with TestClient(create_app(os.getenv("TEST_DATABASE_URL") or "sqlite:///"+temp+"/sales.db")) as c:
                r=c.post("/api/register",json={"name":"Test","email":os.urandom(8).hex()+"@example.test","password":"testpasswd123"})
                h={"X-CSRF-Token":r.json()["csrf"]}
                catalog="Produktname;Artikelnummer;Preis;Beschreibung;Zusaetzliche_Informationen\nBesen;66953;9,90;Holzstiel;\n"
                self.assertEqual(c.post("/api/catalog/import",headers=h,files={"file":("catalog.csv",catalog.encode(),"text/csv")}).status_code,200)
                cid=c.post("/api/test-calls",headers=h).json()["id"]
                def chat(text):return c.post(f"/api/test-calls/{cid}/message",headers=h,json={"message":text}).json()
                for text in ("66953","10 Stück","Nein danke","Anna Huber"):chat(text)
                self.assertIn("Postleitzahl",chat("Musterstraße 10")["reply"])
                self.assertIn("Postleitzahl",chat("Musterstraße 10.9.2020 Beispielstadt")["reply"])
                r=chat("Musterstraße 10, 9, 0, 2, 0")
                self.assertIn("Postleitzahl 9020",r["reply"]);self.assertIn("Ort",r["reply"])
                r=chat("Klangfurt")
                self.assertEqual(r["note_stage"],"address_confirmation")
                self.assertIn("Musterstraße 10, 9020 Klangfurt",r["reply"])
                self.assertEqual(chat("Bestellung bestätigen")["note_stage"],"address_confirmation")
                self.assertEqual(c.get("/api/dashboard").json()["orders"],[])
                chat("Nein");chat("Ort ändern")
                r=chat("Klagenfurt")
                self.assertIn("Musterstraße 10, 9020 Klagenfurt",r["reply"])
                self.assertEqual(chat("Ja")["note_stage"],"choice")
                chat("Ja");chat("Bitte klingeln")
                chat("Postleitzahl ändern")
                r=chat("9.020")
                self.assertEqual(r["note_stage"],"address_confirmation")
                r=chat("Ja")
                self.assertIn("Bitte klingeln",r["reply"])
                self.assertIn("Musterstraße 10, 9020 Klagenfurt",r["reply"])
                self.assertIn("verbindlich",chat("Bestellung bestätigen")["reply"])
                o=c.get("/api/dashboard").json()["orders"][0]
                self.assertEqual((o["customer_name"],o["address"],o["notes"],o["total_cents"]),("Anna Huber","Musterstraße 10, 9020 Klagenfurt","Bitte klingeln",9900))
