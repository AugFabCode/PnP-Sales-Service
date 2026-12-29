"""Strict, atomic catalog import; amounts are integer EUR cents."""
import csv
import io
import re
from decimal import Decimal

HEADERS=("Produktname","Artikelnummer","Preis","Beschreibung","Zusaetzliche_Informationen")
OPTIONAL=("URL","Netto")
MAX_TEXT=12000

def header_key(value):
    import unicodedata
    value=unicodedata.normalize("NFKC",value).strip().casefold()
    return re.sub(r"[ _-]+","",value.replace("ä","ae"))

HEADER_MAP={header_key(k):k for k in HEADERS+OPTIONAL}
HEADER_MAP.update({"produkturl":"URL","produktlink":"URL","link":"URL","preis/brutto":"Preis","brutto":"Preis","bruttopreis":"Preis","netto(optional)":"Netto","nettopreis":"Netto","preis/netto":"Netto"})

# Ambiguous amounts (e.g. 1.234 with no decimal comma) are not guessed.
AMOUNT=r"(?:[0-9]{1,3}(?:\.[0-9]{3})+,[0-9]{1,2}|[0-9]{1,7}(?:[.,][0-9]{1,2})?)"
CURRENCY=r"(?:€|EUR)"
PRICETOKEN=rf"(?:{CURRENCY}\s*)?(?P<amount>{AMOUNT})(?:\s*{CURRENCY})?"
GROSS=r"(?:mit\s*MwSt\.?|inkl(?:usive)?\.?\s*MwSt\.?|brutto)"
NET=r"(?:ohne\s*MwSt\.?|exkl(?:usive)?\.?\s*MwSt\.?|netto)"

def cents(amount):
    if "," in amount:
        amount=amount.replace(".","").replace(",",".")
    number=int(Decimal(amount)*100)
    if not 0<=number<=999999999:raise ValueError("Preis außerhalb des zulässigen Bereichs.")
    return number

def parse_price(value):
    value=re.sub(r"\s+"," ",value.strip())
    # Extract labeled amounts in either order; require the entire field to match.
    first=rf"(?P<first>{AMOUNT})"
    second=rf"(?P<second>{AMOUNT})"
    def token(amount):return rf"(?:{CURRENCY}\s*)?{amount}(?:\s*{CURRENCY})?"
    # Shop exports may append explicitly labeled comparison prices after each
    # package price. Match the entire field; never use the per-unit amount as
    # the price of an order position.
    unit_price=rf"\s*{CURRENCY}\s*{AMOUNT}\s*/\s*[1-9][0-9]*\s*(?:kg|g|l|ml|m|cm|stk\.?|stück|pr\.?|paar)(?!\w)"
    for labels,reverse in (((GROSS,NET),False),((NET,GROSS),True)):
        m=re.fullmatch(token(first)+r"\s*"+labels[0]+unit_price+r"\s*"+token(second)+r"\s*"+labels[1]+unit_price,value,re.I)
        if m:
            a,b=cents(m["first"]),cents(m["second"])
            gross,net=(b,a) if reverse else (a,b)
            if net>gross:raise ValueError("Nettopreis darf nicht über dem Bruttopreis liegen.")
            return gross,net
    for labels,reverse in (((GROSS,NET),False),((NET,GROSS),True)):
        m=re.fullmatch(token(first)+r"\s*"+labels[0]+r"\s*(?:[/|;]\s*)?"+token(second)+r"\s*"+labels[1],value,re.I)
        if m:
            a,b=cents(m["first"]),cents(m["second"])
            gross,net=(b,a) if reverse else (a,b)
            if net>gross:raise ValueError("Nettopreis darf nicht über dem Bruttopreis liegen.")
            return gross,net
    m=re.fullmatch(PRICETOKEN+rf"(?:\s*{GROSS})?",value,re.I)
    if m:return cents(m["amount"]),None
    raise ValueError("Ungültiger oder mehrdeutiger Preis. Bitte einen Eurobetrag oder eindeutig beschriftete Brutto-/Nettopreise angeben.")

def parse_catalog(raw: bytes):
    if not raw or len(raw)>2_000_000:raise ValueError("CSV muss zwischen 1 Byte und 2 MB groß sein.")
    try:
        if raw.startswith((b"\xff\xfe",b"\xfe\xff")):text=raw.decode("utf-16")
        else:
            try:text=raw.decode("utf-8-sig")
            except UnicodeDecodeError:text=raw.decode("cp1252")
    except UnicodeDecodeError:raise ValueError("Bitte CSV als UTF-8, UTF-16 mit BOM oder Windows-1252 speichern.")
    if "\x00" in text:raise ValueError("Ungültige CSV-Zeichenkodierung.")
    # Excel may prefix a delimiter hint e.g. sep=;
    text=text.lstrip("\ufeff")
    hint=re.match(r"^sep=([;,\t])\r?\n",text,re.I)
    if hint:text=text[hint.end():]
    candidates=[]
    for delimiter in ([hint[1]] if hint else [";",",","\t"]):
        try:
            reader=csv.reader(io.StringIO(text,newline=""),delimiter=delimiter,strict=True)
            raw_header=next(reader,[])
        except csv.Error:continue
        header=[HEADER_MAP.get(header_key(k)) for k in raw_header]
        if None not in header and len(header)==len(set(header)) and set(HEADERS)<=set(header)<=set(HEADERS+OPTIONAL):
            candidates.append((reader,header))
    if len(candidates)!=1:
        raise ValueError("CSV benötigt diese Spalten (URL und Netto optional): "+", ".join(HEADERS))
    reader,header=candidates[0]
    rows=[];seen=set()
    try:
        for i,values in enumerate(reader,2):
            if not values or all(not v.strip() for v in values):continue
            if len(values)!=len(header):raise ValueError(f"Zeile {i}: falsche Spaltenzahl.")
            row=dict(zip(header,values))
            name,sku,price,desc,info=(row[k].strip() for k in HEADERS)
            url=row.get("URL","").strip()
            if not name or len(name)>120 or not sku or len(sku)>40 or len(desc)>MAX_TEXT or len(info)>MAX_TEXT or len(url)>2048:
                raise ValueError(f"Zeile {i}: ungültiger Produktname, Artikelnummer oder Text.")
            key=sku.casefold()
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*",sku):raise ValueError(f"Zeile {i}: ungültige Artikelnummer.")
            if key in seen:raise ValueError(f"Zeile {i}: doppelte Artikelnummer.")
            seen.add(key)
            if url:
                from urllib.parse import urlsplit
                try:
                    parsed=urlsplit(url)
                    if parsed.scheme not in {"http","https"} or not parsed.hostname or parsed.username or parsed.password or any(ch.isspace() for ch in url):raise ValueError()
                except ValueError:raise ValueError(f"Zeile {i}: ungültige Produkt-URL.")
            try:
                gross,net=parse_price(price)
                if separate:=row.get("Netto","").strip():
                    m=re.fullmatch(PRICETOKEN+rf"(?:\s*{NET})?",separate,re.I)
                    if not m:raise ValueError("Ungültiger separater Nettopreis.")
                    value=cents(m["amount"])
                    if value>gross:raise ValueError("Nettopreis darf nicht über dem Bruttopreis liegen.")
                    if net is not None and net!=value:raise ValueError("Widersprüchliche Nettopreise.")
                    net=value
            except ValueError as exc:raise ValueError(f"Zeile {i}: {exc}") from exc
            rows.append(dict(sku=sku,name=name,price_cents=gross,net_price_cents=net,description=desc,additional_info=info,url=url))
            if len(rows)>5000:raise ValueError("Maximal 5000 Produkte je Sortiment.")
    except csv.Error:raise ValueError("Ungültiges CSV-Format.")
    if not rows:raise ValueError("Das Sortiment ist leer.")
    return rows

def money(cents):
    return f"{cents//100},{cents%100:02d} Euro"

def all_products(c):
    return c.all("SELECT * FROM products ORDER BY name,sku")

def overwrite(c,rows):
    c.execute("DELETE FROM products")
    for p in rows:
        c.execute("INSERT INTO products (sku,name,price_cents,description,additional_info,net_price_cents,url) VALUES (?,?,?,?,?,?,?)",(p["sku"],p["name"],p["price_cents"],p["description"],p["additional_info"],p["net_price_cents"],p["url"]))

def order_rows(c,tid):
    orders=c.all("SELECT * FROM orders WHERE tenant_id=? ORDER BY created DESC,id DESC LIMIT 1000",(tid,))
    for order in orders:
        order["items"]=c.all("SELECT sku,name,quantity,price_cents FROM order_items WHERE order_id=? ORDER BY sku",(order["id"],))
    return orders

def export_orders(rows):
    out=io.StringIO(newline="")
    writer=csv.writer(out,delimiter=";")
    writer.writerow(["Bestellnummer","Name","Adresse","Artikelnummer","Produktname","Menge","Einzelpreis_EUR","Gesamtpreis_EUR","Notiz","Status","Herkunft","Warenwert_Bestellung_EUR","Versandkosten_Bestellung_EUR","Endbetrag_Bestellung_EUR","Mindestbestellwert_EUR","Versandkostenfrei_ab_EUR"])
    def safe(v):
        return "'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@","\t","\r")) else v
    for o in rows:
        for idx,item in enumerate(o["items"]):
            def euro(cents):return f"{cents//100}.{cents%100:02d}" if cents is not None else ""
            quote=(euro(o["subtotal_cents"] if o.get("subtotal_cents") is not None else o["total_cents"]),euro(o.get("shipping_cents",0)),euro(o["total_cents"]),euro(o.get("minimum_order_cents",0)),euro(o.get("free_shipping_from_cents"))) if idx==0 else ("",)*5
            writer.writerow([safe(v) for v in (o["id"],o["customer_name"],o["address"],item["sku"],item["name"],item["quantity"],f'{item["price_cents"]/100:.2f}',f'{item["quantity"]*item["price_cents"]/100:.2f}',o["notes"],o["status"],o["source"],*quote)])
    return "\ufeff"+out.getvalue()
