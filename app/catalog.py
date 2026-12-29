"""Strict, atomic catalog import; amounts are integer EUR cents."""
import csv
import io
import re
from decimal import Decimal

HEADERS=("Produktname","Artikelnummer","Preis","Beschreibung","Zusaetzliche_Informationen")

def parse_catalog(raw: bytes):
    if not raw or len(raw)>2_000_000:raise ValueError("CSV muss zwischen 1 Byte und 2 MB groß sein.")
    try:text=raw.decode("utf-8-sig")
    except UnicodeDecodeError:raise ValueError("Bitte CSV als UTF-8 speichern.")
    first=text.splitlines()[0] if text.splitlines() else ""
    delimiter=";" if first.count(";")==4 else ","
    reader=csv.DictReader(io.StringIO(text,newline=""),delimiter=delimiter,strict=True)
    if tuple(reader.fieldnames or [])!=HEADERS:
        raise ValueError("CSV-Spalten müssen exakt lauten: "+", ".join(HEADERS))
    rows=[];seen=set()
    try:
        for i,row in enumerate(reader,2):
            if None in row or any(v is None for v in row.values()):raise ValueError(f"Zeile {i}: falsche Spaltenzahl.")
            name,sku,price,desc,info=(row[k].strip() for k in HEADERS)
            if not name or len(name)>120 or not sku or len(sku)>40 or len(desc)>1200 or len(info)>1200:
                raise ValueError(f"Zeile {i}: ungültiger Produktname, Artikelnummer oder Text.")
            key=sku.casefold()
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*",sku):raise ValueError(f"Zeile {i}: ungültige Artikelnummer.")
            if key in seen:raise ValueError(f"Zeile {i}: doppelte Artikelnummer.")
            seen.add(key)
            price=price.removesuffix("€").strip().replace(",",".")
            if not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,2})?",price):
                raise ValueError(f"Zeile {i}: Preis als Eurobetrag mit maximal zwei Nachkommastellen angeben.")
            rows.append(dict(sku=sku,name=name,price_cents=int(Decimal(price)*100),description=desc,additional_info=info))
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
        c.execute("INSERT INTO products VALUES (?,?,?,?,?)",(p["sku"],p["name"],p["price_cents"],p["description"],p["additional_info"]))

def order_rows(c,tid):
    orders=c.all("SELECT * FROM orders WHERE tenant_id=? ORDER BY created DESC,id DESC LIMIT 1000",(tid,))
    for order in orders:
        order["items"]=c.all("SELECT sku,name,quantity,price_cents FROM order_items WHERE order_id=? ORDER BY sku",(order["id"],))
    return orders

def export_orders(rows):
    out=io.StringIO(newline="")
    writer=csv.writer(out,delimiter=";")
    writer.writerow(["Bestellnummer","Name","Adresse","Artikelnummer","Produktname","Menge","Einzelpreis_EUR","Gesamtpreis_EUR","Notiz","Status","Herkunft"])
    def safe(v):
        return "'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@","\t","\r")) else v
    for o in rows:
        for item in o["items"]:
            writer.writerow([safe(v) for v in (o["id"],o["customer_name"],o["address"],item["sku"],item["name"],item["quantity"],f'{item["price_cents"]/100:.2f}',f'{item["quantity"]*item["price_cents"]/100:.2f}',o["notes"],o["status"],o["source"])])
    return "\ufeff"+out.getvalue()
