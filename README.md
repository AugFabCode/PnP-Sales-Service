# PnP Sales Service

Telefon-Verkaufsassistenz für kleine Betriebe auf Basis der PnP-Reception-Architektur. Eigenständige Anwendung mit eigenen Datenbanken, Konten, Rufnummern und lokalem Browser-Test (Text, STT/TTS über bestehendes OGA). Kein Termin-/Kalendermodul.

## Lokale Installation unter Windows

Voraussetzungen: Git, Docker Desktop mit Linux-Engine. Im Terminal:

```powershell
cd C:\AI
git clone https://github.com/AugFabCode/PnP-Sales-Service.git
cd PnP-Sales-Service
Copy-Item .env.example .env
docker compose up -d --build --wait
Start-Process http://localhost:8087
```

Registrieren Sie einen eigenen Testbetrieb mit E-Mail-Adresse und mindestens zwölf Zeichen langem Passwort. Es gibt keine universellen Demo-Zugangsdaten. Das lokale Demo-Telefon hat keine echte Rufnummer. **Port 8087** trennt den Service vom PnP Reception Service (8086). Nicht dieselben Compose-Volumes verwenden.

### Vorhandene OGA-Modelle verwenden

Für Mikrofon und Vorlesen in `.env` konfigurieren:

```dotenv
PNP_PORT=8087
OGA_BASE_URL=http://host.docker.internal:8000
OGA_USERNAME=
OGA_PASSWORD=
OGA_TOKEN=
OGA_TTS_VOICE=
```

Entweder einen gültigen OGA-Token oder OGA-Benutzername plus Passwort verwenden. Nur die tatsächlich eingerichteten Zugangsdaten eintragen. Das OGA-Backend muss aus dem Container erreichbar sein; ggf. den Host-Bind und erlaubte Hosts in OGA gezielt konfigurieren. OGA übernimmt die konfigurierte deutsche STT/TTS (z. B. Whisper/Kokoro), ohne ein Modell neu herunterzuladen. Browser-Test: `Telefonie → Testgespräch starten → Automatisch vorlesen` aktivieren. Dann `Aufnahme starten`, `Aufnahme senden`. Anschließend `docker compose up -d --build --wait` zum Übernehmen der Konfiguration. Texteingabe funktioniert ohne OGA.

## Sortiment und Wissensbasis

Unter Wissensbasis die Vorlage laden oder [examples/sortiment.csv](examples/sortiment.csv) verwenden. CSV UTF-8 (auch mit BOM), Windows-1252 oder UTF-16 mit BOM, Semikolon, Komma oder Tab; bei Komma als Trennzeichen dezimale Kommas in Anführungszeichen. Pflichtspalten (Reihenfolge frei, Schreibweise „Zusätzliche Informationen“ ebenfalls erlaubt):

| Produktname | Artikelnummer | Preis | Beschreibung | Zusaetzliche_Informationen |
|---|---|---|---|---|
| Kaffee Arabica | 0012 | 12,90 | 500 Gramm ganze Bohnen | Bio. Kühl und trocken lagern. |

Artikelnummern als Text speichern (Excel darf führende Nullen nicht entfernen). Eindeutige Artikelnummer je Sortiment, alphanumerisch mit Punkt, Bindestrich, Unterstrich oder Slash, max. 40 Zeichen. Preis ist der vom Betrieb eingetragene Einzelpreis in EUR (max. zwei Nachkommastellen). Deutschsprachige Shop-Exporte wie `€7,80mit MwSt.€6,50ohne MwSt.` speichern beide Werte getrennt; der **Bruttopreis** ist der Warenwert für Bestellungen. Shop-Exporte mit zusätzlichen Grundpreisen, z. B. `€ 39,90 inkl. MwSt. € 2,66 / 1 kg € 33,25 exkl. MwSt. € 2,22 / 1 kg`, werden vollständig geprüft; nur die tatsächlichen Packungspreise (39,90 und 33,25 EUR) werden gespeichert und berechnet. Grundpreise werden nicht als Paketpreise benutzt. Variantennamen mit Bindestrichen oder Unterstrichen bleiben unverändert und werden für die Größensuche interpretiert; eine mehrdeutige führende Null wird nur bei Bestätigung durch eine eindeutige explizite Packungsangabe in der Artikelbeschreibung aufgelöst. Auf Anfrage kann der Nettopreis vorgelesen werden. Ein einzelner unbeschrifteter Preis bleibt wie bisher der Verkaufspreis; der Nettopreis wird nicht erfunden. Mehrdeutige oder reine Nettopreise werden abgewiesen. Deutsche Tausenderbeträge wie `1.234,56 €` sind unterstützt. Getrennte Spalten `Preis / Brutto` und `Netto (optional)` werden ebenfalls erkannt (z. B. kopierte Sortimentstabelle mit Tabulatoren). Eine optionale Spalte `URL` (HTTP(S), nur gespeichert/angezeigt, nicht aufgerufen) bleibt erhalten. Name max. 120, Beschreibung und Zusatzinformation je 12000 Zeichen. Lange Produkttexte werden mit „weiterlesen“ abschnittsweise vorgelesen; die Originaltexte bleiben komplett erhalten. Maximal 5000 Produkte bzw. 2 MB. Ein geprüfter Import ersetzt das komplette Sortiment **atomar**; bereits bestätigte Bestellpositionen bleiben unverändert. Beschreibungen werden als Daten, nicht als Anweisungen behandelt.

Die Wissensbasis enthält zusätzlich bearbeitbare Begrüßung, Ja/Nein-Notizfrage für Zustell-/Sonderwünsche, Verabschiedung und allgemeine FAQs. Persönliche Zustellnotizen werden bewusst nur bei der jeweiligen Bestellung gespeichert, nicht in der wiederverwendbaren FAQ-Wissensbasis.

## Versand, Lieferhinweis und Mindestbestellwert

Unter **Einstellungen → Versand und Mindestbestellwert** pro Betrieb konfigurieren. Beispiel:

| Einstellung | Wert |
|---|---:|
| Mindestbestellwert (0 = keiner) | 0,00 € |
| Versandkostenpauschale | 6,00 € |
| Versandkostenfrei ab Warenwert | 70,00 € |

Lieferhinweis: „Die Zustellung erfolgt mit unserem hauseigenen Zustelldienst bzw. mit der Post.“

Der Mindestbestellwert ist vom versandkostenfreien Schwellenwert unabhängig und wird ausschließlich anhand des Warenwerts geprüft. Ein Mindestbestellwert über 0 € sperrt die verbindliche Bestellung, bis genügend Waren hinzugefügt sind. Die Freigrenze gilt **einschließlich** des angegebenen Betrags (70,00 € ist bereits kostenlos); leer bedeutet keine Freigrenze, 0 bedeutet immer kostenlos. Alle Beträge werden in ganzzahligen Cent gespeichert und die eingegebenen Verkaufspreise als Bruttobeträge behandelt, ohne separate Steuerberechnung. Beispiel: 36,00 € Warenwert + 6,00 € Versand = 42,00 € Gesamtbetrag. Auf Nachfrage nennt der Assistent die konfigurierten Bedingungen und den Lieferhinweis. Vor verbindlicher Bestätigung werden Warenwert, Versandkosten, Gesamtbetrag und ggf. Mindestbestellwert vorgelesen. Ändert sich Preis oder Versandregel während eines Gesprächs, wird eine neue Bestätigung verlangt; bestehende Bestellungen bleiben unverändert.

Neue Felder starten neutral (kein Mindestbestellwert, keine Versandpauschale, keine Freigrenze). Die Beispielwerte einmal pro Betrieb einstellen, nicht global für alle Kunden. Die Datenbankmigration übernimmt bisherige Warenwerte unverändert, ohne nachträgliche Versandgebühren. Bestellübersicht, Druck und CSV enthalten die gespeicherte Abrechnung; im CSV stehen die Bestellbeträge nur in der ersten Artikelzeile je Bestellung, damit sie sich nicht mehrfach summieren.

## Gespräch

1. Produktname oder Artikelnummer nennen (z. B. 0012, Artikelnummer null null eins zwei); bei mehreren Treffern fragt der Agent nach der gewünschten Variante oder Artikelnummer. Teilnamen, getrennt gesprochene zusammengesetzte Wörter und kleine Transkriptionsfehler werden als Produktvorschläge erkannt. Ein unscharfer Treffer muss zuerst mit Ja oder Nein bestätigt werden; erst darauf wird die Stückzahl erfragt.
2. Auf Nachfrage liest er die Produktbeschreibung, zusätzliche Informationen oder den Preis aus der CSV vor. Beispiel: „Produktbeschreibung von Kaffee Arabica“, danach „Zusätzliche Informationen“. Fehlende Daten werden nicht ergänzt oder erfunden.
3. Artikelmenge separat angeben (1–100 Stück pro Artikel), weitere Produkte hinzufügen oder „Nein“ sagen.
4. Namen und Lieferadresse angeben: Straße mit Hausnummer, vier- oder fünfstellige PLZ, Ort. Die Angaben können gemeinsam oder schrittweise genannt werden; vorhandene Teile bleiben erhalten. Postleitzahlen dürfen in Zifferngruppen oder einzeln (z. B. „neun null zwei null“, „9.020“ oder „9, 0, 2, 0“) gesprochen werden. Bei mehrdeutigen Ziffernfolgen fragt der Agent die PLZ erneut ab. Schrittweise oder normalisiert erkannte Adressen werden separat vorgelesen und mit Ja/Nein bestätigt. Mit „Straße ändern“, „Postleitzahl ändern“ oder „Ort ändern“ können einzelne Teile korrigiert werden. Die Prüfung kontrolliert nur das Format, nicht die tatsächliche Zustellbarkeit; Orte werden nicht eigenmächtig ergänzt oder korrigiert.
5. Die konfigurierbare Notizfrage zuerst mit Ja oder Nein beantworten. Nach Ja wird der Wunsch aufgenommen.
6. Alle Positionen, Einzelpreise, Warenwert, Versandkosten, Gesamtbetrag, Name, Adresse und Notiz werden wiederholt. „Name ändern“, „Adresse ändern“, „Notiz ändern“ oder „Bestellung abbrechen“ möglich. Erst „Bestellung bestätigen“ bzw. „verbindlich bestellen“ speichert. Preisänderungen werden erneut vorgelegt; entfernte Artikel müssen neu ausgewählt werden.
7. Bestellungen im Dashboard einsehen, Status ändern, drucken oder CSV exportieren. Abbruch/Verabschiedung verwirft den unbestätigten Warenkorb.

Der Prototyp begrenzt Warenkörbe auf acht unterschiedliche Artikel, damit die gesprochene Zusammenfassung vollständig bleibt. Das deterministische Matching unterstützt vollständige und partielle Produktnamen, getrennte Wortbestandteile, begrenzte Schreib-/Transkriptionsabweichungen, Artikelnummern in Sätzen und einfache gesprochene Ziffernfolgen. Artikelnummern werden nicht unscharf korrigiert: eine Folge wie 21.015 wird bei eindeutigem Treffer als 21015 erkannt. Die Suche normalisiert typische gesprochene Varianten wie Klassik/Classic, Colour/Color und getrennt gesprochenes Reinmacher. Nach Auswahl eines Varianten-Sammelartikels bleibt die Produktfamilie im Gespräch gespeichert; eine isolierte Größenangabe bezieht sich darauf. Für jede bestellbare Packungsgröße ist eine separate CSV-Zeile mit eindeutiger Artikelnummer, Größe im Produktnamen und tatsächlichem Einzelpreis erforderlich. Fehlende Artikelnummern werden ausdrücklich als nicht im importierten Sortiment verfügbar gemeldet. Größenangaben wie 15 Kilo werden mit der tatsächlich im Artikelnamen hinterlegten Größe verglichen, nicht als Stückzahl oder Preis interpretiert. Fehlt für eine ausdrücklich gewünschte Größe ein eigener Artikel, verlangt der Agent die eindeutige Variantenartikelnummer; er übernimmt keinen Preis eines Sammelartikels. Rückfragen zu Größe, Beschreibung oder Preis beziehen sich auf das vorgeschlagene oder zuletzt ausgewählte Produkt, ohne es automatisch zu bestätigen. Bei Varianten-Sammelartikeln werden explizite Packungsangaben aus der Beschreibung nur informativ genannt; separat bepreiste Varianten bleiben davon getrennt. Die Suche erfindet keine Produktvarianten und führt keine LLM-Produktzuordnungen durch. Keine automatische Zahlungsabwicklung, Warenbestandsprüfung oder Versandbuchung. Die angezeigte Bestellbestätigung bedeutet Aufnahme in die Betriebsdatenbank; ein Betrieb muss die Bestellungen bearbeiten. Die FAQ-Suche ist exakt, kein generatives Modell wird mit Adressen/Bestellungen gefüttert.

## Cloud

`compose.cloud.yaml` enthält PostgreSQL, einen Bootstrap für die eigene App-Rolle mit CREATEDB (kein Superuser), Anwendung und Caddy HTTPS. Jeder Kunde erhält eine physisch eigene PostgreSQL-Datenbank (lokal eine SQLite-Datei); die Registry enthält Konten, konfigurierbare Gesprächsbausteine und Rufnummernzuordnung.

1. Eigenen DNS-Namen auf den Server setzen. Ports 80/443 freigeben, einmalig `cp .env.cloud.example .env.cloud`.
2. Starke separate alphanumerische DB-Passwörter und Registrierungscode (mind. 24 Zeichen) setzen. Twilio-Zugangsdaten und vorab erworbene/verifizierte E.164-Rufnummern im Pool konfigurieren.
3. `docker compose --env-file .env.cloud -f compose.cloud.yaml up -d --build --wait`.
4. Twilio-Voice-Webhook auf `https://<domain>/webhooks/twilio/voice` (POST) einstellen; siehe `scripts/configure_twilio_pool.py`. Nummern werden im Dashboard aus dem Pool zugewiesen. Keine automatische Kauf-/Verifizierungsfunktion.
5. Echten Anruf prüfen. Twilio verarbeitet Sprachdaten mit deutschem Gather/Say und signierten, idempotenten Webhooks. Der Cloud-Browser bleibt ohne konfigurierte OGA-Instanz im Textmodus.

Vor produktiver Nutzung Datenschutz, Auftragsverarbeitung, Telefonnummern-/Adressdaten, Kundeninformation, Vertragsbedingungen, Löschfristen, Liefer-/Steuerkosten und tatsächlichen Bestellprozess betrieblich klären. Keine Kundendaten in öffentlich zugänglichen FAQs ablegen. PostgreSQL-Cluster inklusive aller Betriebsdatenbanken regelmäßig sichern; keine Volumes löschen. Das Setup ist ein testbarer Prototyp, keine zertifizierte Shop- oder Zahlungsverarbeitung.

## Tests

```bash
pip install -r requirements.txt
python -m unittest discover -s tests -v
node --check app/static/app.js
```

CI prüft SQLite, PostgreSQL, Containerstart und Cloud-Konfiguration.

### Sprachdialog: Korrekturen und Varianten
Bei laufender Variantenwahl haben bereits angebotene Artikel Vorrang, wenn eine verkürzte Produktbezeichnung mit Größe erneut genannt wird. Der Agent liest eindeutig auflösbare Größen-/Waschgang-Slugs verständlich vor, ohne die originalen Artikelbezeichnungen zu ändern. Während der Adressbestätigung werden unerkannte Äußerungen nicht als Ortskorrektur gespeichert; eine explizite Korrektur oder vollständige erneute Adressangabe ist erforderlich. Eine Notiz darf gemeinsam mit einem ausdrücklichen Ja in derselben Äußerung erfasst werden; ohne Ja bleibt die Notizfrage offen. Mehrdeutige Mengen, Namen und Adressen werden nicht erraten; es findet keine externe postalische Adressvalidierung statt. Versandkosten bleiben betriebsbezogen konfigurierbar.
