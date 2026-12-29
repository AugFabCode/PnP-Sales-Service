"""Deterministic sales state machine shared by browser and signed phone calls."""
import re
import time
import unicodedata
from .catalog import all_products, money
from .billing import bill, minimum_message, bill_message, shipping_policy
from .security import uid
from .search import lookup, sizes, tokens, article_code, related_variant, Match, SIZE, product_measurements, spoken_product_name
from .address import empty_address, format_address, parse_address, valid_address, capture_address, next_address_question, clean

def norm(s):
    return " ".join(re.findall(r"\w+",unicodedata.normalize("NFKC",s).casefold()))

YES={"ja","ja bitte","ja gerne","gerne"}
NO={"nein","nein danke","keine weiteren","das war alles","das ist alles","das wäre alles","das waere alles","das reicht","sonst nichts","nichts weiter","das ist alles danke","das war alles danke","mehr brauche ich nicht","keine weiteren produkte"}
CONFIRM={"bestellung bestätigen","bestellung bestaetigen","verbindlich bestellen","ja bestellung bestätigen"}
# Anchored follow-up grammar: a question referring to "das/dieses Produkt"
# must not consume a new explicitly named product.
SIZE_QUESTION=re.compile(r"(?:(?:bitte|können sie mir sagen|ich möchte wissen) )?(?:(?:welche|in welchen|in welcher|was für eine) (?:packungs|gebinde)?grö(?:ße|ßen|sse|ssen)(?: (?:ist das|hat das|hat es|hat dieses produkt|gibt es|gibt es davon|sind verfügbar|ist verfügbar|gibt es das|haben sie|ist das produkt))?|wie (?:groß|gross|schwer) ist (?:das|es|dieses produkt)|(?:welche|wie viele) (?:packungsgrößen|gebinde|größen|kilogramm|kilo|liter)(?: (?:gibt es|hat das|sind das|sind enthalten|hat es))?|(?:packungsgröße|gebindegröße|größe|größen)(?: bitte)?)(?: bitte)?")
CONTEXT_INFO=re.compile(r"(?:(?:bitte|können sie mir|kannst du mir|lesen sie mir|nennen sie mir|ich möchte|ich hätte gerne|gibt es|was sind|wie lautet) )?(?:(?:die|den|eine|mehr|weitere|zusätzliche) )*(?:produktbeschreibung|beschreibung|informationen?|zusatzinformationen?|details|preis|nettopreis|bruttopreis|netto|brutto|preis ohne mwst|preis mit mwst)(?: (?:bitte|vorlesen|nennen|wissen|dazu|zu diesem produkt|zu dem produkt|darüber))*|(?:was|wie viel|wieviel) kostet (?:das|es|dieses produkt)|was ist das|was enthält (?:das|es|dieses produkt)")
INFO=re.compile(r"\b((?:produkt)?beschreibung|(?:produkt|zusatz)?informationen?|details|preis|nettopreis|bruttopreis|netto|brutto|mwst|kostet|kosten|teuer|was ist|was enthält|erzählen|vorlesen)\b")
NUMBERS={"ein":1,"eins":1,"eine":1,"einen":1,"zwei":2,"drei":3,"vier":4,"fünf":5,"sechs":6,"sieben":7,"acht":8,"neun":9,"zehn":10,"elf":11,"zwölf":12}

def is_farewell(message):
    n=norm(message)
    return bool(not message.rstrip().endswith("?") and (n in {"auf wiedersehen","auf wiederhören","tschüss","ciao","ich habe mich verwählt","gespräch beenden"} or re.search(r"\b(?:ich habe mich verwählt|ich hab mich verwählt|falsch verbunden)\b",n) or re.search(r"(?:[.!;,]\s*|\bdanke\s+)(?:auf wiedersehen|auf wiederhören|tschüss)[.!]*$",message.casefold())))

def start_state():
    return {"turn":0,"last_reply":"","stage":"product","cart":[],"selected":None,"last_product":None,"customer_name":"","address":"","address_draft":{},"address_check":"","notes":"","notes_decided":False,"info_remainder":"","product_choice":None,"product_options":[],"variant_blocked":[],"variant_family":[],"variant_size":"","quoted_bill":None}

def match_products(message,products):
    result=lookup(message,products)
    return [] if result.missing_size else result.candidates

def qty(message):
    t=norm(message)
    t=re.sub(r"^(?:ich (?:hätte|haette|möchte|moechte|nehme|brauche)(?: gerne| gern| bitte)?|bitte) ","",t)
    if t in NUMBERS:return NUMBERS[t]
    m=re.fullmatch(r"(\d{1,3})(?: stück| stk| exemplare)?",t)
    if not m:
        w=re.fullmatch(r"("+"|".join(NUMBERS)+r")(?: stück| stk| exemplare)",t)
        return NUMBERS[w[1]] if w else None
    n=int(m[1]);return n if 1<=n<=100 else None

def valid_name(s):
    s=s.strip(" ,.!?")
    return 2<=len(s)<=120 and bool(re.fullmatch(r"[^\W\d_]+(?:[ .’'-]+[^\W\d_]+)*",s)) and norm(s) not in YES|NO|CONFIRM and not re.search(r"\b(bestellen|bestellung|ändern|weiter|abbrechen|danke|bitte)\b",norm(s))

def total(s):return sum(i["price_cents"]*i["quantity"] for i in s["cart"])

def summary(s,tenant):
    quote=bill(s["cart"],tenant)
    if problem:=minimum_message(quote):
        s["stage"]="more";s["quoted_bill"]=None;s["selected"]=None
        return problem
    s["quoted_bill"]=quote
    lines="; ".join(f'{i["quantity"]} Stück {i.get("spoken_name",i["name"])} (Artikel {i["sku"]}) zu {money(i["price_cents"])}' for i in s["cart"])
    return f'Ihre Bestellung: {lines}. {bill_message(quote)} Name: {s["customer_name"]}. Lieferadresse: {s["address"]}. Notiz: {(s["notes"] or "keine").rstrip(".!?")}. Ist alles richtig? Für Änderungen sagen Sie Name ändern, Adresse ändern oder Notiz ändern. Sagen Sie Bestellung bestätigen, um die Bestellung verbindlich aufzugeben.'

def note_question(s,tenant):
    s["stage"]="note_choice"
    return tenant["note_prompt"]+" Bitte antworten Sie zuerst mit Ja oder Nein."

ADDRESS_FIELDS={
    "straße ändern":"street","strasse ändern":"street","hausnummer ändern":"street",
    "straße und hausnummer ändern":"street","strasse und hausnummer ändern":"street",
    "postleitzahl ändern":"postal_code","plz ändern":"postal_code",
    "ort ändern":"city","stadt ändern":"city",
}
ADDRESS_COMMANDS={"adresse ändern","lieferadresse ändern"}|set(ADDRESS_FIELDS)
NAME_COMMANDS={"name ändern","namen ändern","die name ändern","namä endan","namä enden","nam e inden","name enden","name aendern","namen aendern"}
ADDRESS_ALIASES={"ort aendern":"ort ändern","stadt aendern":"stadt ändern","art ende erden":"ort ändern","art ändern":"ort ändern","ort enden":"ort ändern","ort endern":"ort ändern","plz aendern":"plz ändern","postleitzahl aendern":"postleitzahl ändern","adresse aendern":"adresse ändern","strasse aendern":"straße ändern"}


def affirmative_note(raw):
    # Explicit affirmative must be a separate leading word or trailing
    # sentence. A bare wish without assent is still not recorded.
    m=re.fullmatch(r"ja[ ,.:!]+(.+)",raw,re.I)
    if not m:m=re.fullmatch(r"(.+?)[.!?,;]\s*ja[.!?]*",raw,re.I)
    if not m:return None
    note=m[1].strip()
    if not note or norm(note) in YES|NO|CONFIRM or len(note)>500:return None
    return note

def record_note(s,tenant,note):
    s["notes"]=note;s["notes_decided"]=True;s["stage"]="confirmation"
    return summary(s,tenant)

def address_edit_start(s,t,return_stage):
    current=parse_address(s["address"]) or empty_address()
    s["stage"]=return_stage
    s["address_check"]=""
    if t in ADDRESS_FIELDS:
        current[ADDRESS_FIELDS[t]]=""
        s["address_draft"]=current
        return next_address_question(current)
    s["address_draft"]=empty_address()
    return "Bitte nennen Sie die neue Straße und Hausnummer. Sie können auch die vollständige Lieferadresse nennen."

def complete_address(s,tenant,stage):
    s["address"]=format_address(s["address_draft"])
    s["address_draft"]={};s["address_check"]=""
    if stage=="address_edit":
        s["stage"]="confirmation";return summary(s,tenant)
    return "Lieferadresse: "+s["address"]+". "+note_question(s,tenant)

def address_turn(s,tenant,raw,t,stage):
    draft=s.get("address_draft") or empty_address()
    check=s.get("address_check","")
    t=ADDRESS_ALIASES.get(t,t)
    if t in ADDRESS_COMMANDS:
        if t in ADDRESS_FIELDS:
            draft[ADDRESS_FIELDS[t]]=""
        else:draft=empty_address()
        s["address_draft"]=draft;s["address_check"]=""
        return next_address_question(draft)
    if check=="confirm":
        if t in YES:return complete_address(s,tenant,stage)
        if t in NO:
            s["address_check"]="correction"
            return "Was möchten Sie korrigieren? Sagen Sie Straße ändern, Postleitzahl ändern oder Ort ändern."
        # A confirmation is not a free-form city field. Noise or a misheard
        # command must never replace a previously captured address.
        if not parse_address(raw):
            return "Ich konnte die Korrektur nicht eindeutig verstehen. Die vorgemerkte Adresse bleibt: "+format_address(draft)+". Bitte sagen Sie Ja, Nein oder ausdrücklich Ort ändern, Straße ändern oder Postleitzahl ändern."
    if check=="correction" and not parse_address(raw):
        return "Bitte wählen Sie zuerst, was Sie ändern möchten: Straße ändern, Postleitzahl ändern oder Ort ändern."
    was_partial=any(draft.values())
    draft=capture_address(draft,raw)
    s["address_draft"]=draft
    question=next_address_question(draft)
    if question:
        s["address_check"]=""
        return question
    # Standard complete addresses keep the established workflow. Piecemeal or
    # normalized speech gets an extra readback; never guess locality or PLZ.
    if was_partial or check or clean(raw).strip(" .!?")!=format_address(draft):
        s["address_check"]="confirm"
        return "Ich habe folgende Lieferadresse verstanden: "+format_address(draft)+". Ist die Adresse richtig? Bitte antworten Sie mit Ja oder Nein. Sie können auch Straße ändern, Postleitzahl ändern oder Ort ändern sagen."
    return complete_address(s,tenant,stage)

def add_item(s,p,n):
    if len(s["cart"])>=8 and not any(i["sku"]==p["sku"] for i in s["cart"]):return "Maximal 8 verschiedene Artikel pro Bestellung."
    old=next((i for i in s["cart"] if i["sku"]==p["sku"]),None)
    if old and old["quantity"]+n>100:return "Maximal 100 Stück je Artikel. Bitte nennen Sie eine kleinere Anzahl."
    if old:
        old.update(price_cents=p["price_cents"],name=p["name"],spoken_name=spoken_product_name(p),quantity=old["quantity"]+n)
    else:s["cart"].append({k:p[k] for k in ("sku","name","price_cents")}|{"quantity":n,"spoken_name":spoken_product_name(p)})
    s["stage"]="more"
    return f'{n} Stück {spoken_product_name(p)} vorgemerkt. Möchten Sie noch ein weiteres Produkt bestellen?'

def price_label(product):
    return money(product["price_cents"])+(" inklusive MwSt." if product.get("net_price_cents") is not None else "")

def read_information(s,text):
    # Keep every data character in the catalog. Deliver long texts in chunks
    # safely below the existing OGA TTS limit rather than silently truncating.
    if len(text)<=1800:
        s["info_remainder"]=""
        suffix=context_prompt(s)
        return text+suffix
    boundary=text.rfind(" ",0,1800)
    if boundary<500:boundary=1800
    s["info_remainder"]=text[boundary:].lstrip()
    return text[:boundary]+" … Sagen Sie weiterlesen für den nächsten Abschnitt."

def context_prompt(s):
    if s.get("product_choice"):return " Ist das das gewünschte Produkt? Bitte antworten Sie mit Ja oder Nein."
    if s.get("product_options"):return " Welche Variante möchten Sie? Bitte nennen Sie die Größe, den Namen oder die Artikelnummer."
    if s.get("variant_family"):return " Bitte nennen Sie die gewünschte Größe oder Variantenartikelnummer."
    if s["stage"]=="quantity":return " Wie viele Stück möchten Sie bestellen?"
    return " Sie können dieses Produkt bestellen oder ein anderes Produkt nennen."

def described_pack_sizes(p):
    # Extract only the explicit package/yield notation, not arbitrary weights
    # (e.g. washing loads or dosage). These are informational, not orderable.
    desc=p.get("description","")+" "+p.get("additional_info","")
    result={}
    for m in SIZE.finditer(desc):
        if re.match(r"\s*(?:=|für ca\.)",desc[m.end():],re.I):
            for key in sizes(m[0]):result[key]=f"{m[1]} {m[2].lower()}"
    return result

def title_sizes(p):
    return product_measurements(p)

def size_reply(s,p,products):
    if is_variant_parent(p):
        related=[v for v in products if not is_variant_parent(v) and related_variant(p,v) and title_sizes(v)]
        described=described_pack_sizes(p)
        variants={key:value for v in related for key,value in title_sizes(v).items()}
        text=f'{p["name"]} ist ein Sammelartikel ohne eindeutig zugewiesene Packungsgröße.'
        if described:
            text+=" In der Beschreibung werden "+", ".join(described[k] for k in sorted(described))+" genannt."
        if variants:
            text+=" Separat mit Artikelnummer und Preis hinterlegt: "+", ".join(f'{v["name"]} (Artikel {v["sku"]})' for v in related[:5])+"."
        else:text+=" Es ist keine konkrete Variante separat mit Artikelnummer und Preis hinterlegt."
        if s.get("product_choice"):return text+" Meinen Sie dieses Produkt? Sie können auch direkt die gewünschte Größe nennen."
        return text+context_prompt(s)
    known=title_sizes(p)
    if known:
        text=f'{spoken_product_name(p)}: Laut Produktdaten: '+", ".join(known[k] for k in sorted(known))+"."
    else:
        text=f'Für {p["name"]} ist keine eindeutige Größe im Artikelnamen hinterlegt.'
        described=described_pack_sizes(p)
        if described:text+=" In der Beschreibung steht "+", ".join(described[k] for k in sorted(described))+"."
    return text+context_prompt(s)

def is_variant_parent(p):
    desc=p.get("description","")+" "+p.get("additional_info","")
    pack_sizes=described_pack_sizes(p)
    return bool(re.search(r"bitte\s+produktvariante\s+wählen",desc,re.I) or
                (not product_measurements(p) and (len(pack_sizes)>1 or (re.fullmatch(r"V\d+",p["sku"],re.I) and len(desc.strip())>=80 and desc.strip()[:40] in desc.strip()[40:]))))

def remember_variants(s,products,requested=""):
    clear_selection(s)
    s["variant_family"]=[p["sku"] for p in products]
    s["variant_blocked"]=[p["sku"] for p in products]
    s["variant_size"]=requested

def reset_variants(s):
    s["variant_family"]=[];s["variant_blocked"]=[];s["variant_size"]=""

def missing_variant(s,products,requested):
    remember_variants(s,products,requested)
    names="; ".join(p["name"] for p in products[:3])
    return "Für die gewünschte Größe ist kein eigener Artikel mit eindeutigem Preis hinterlegt. Gefunden: "+names+". Bitte nennen Sie die Artikelnummer dieser Größe oder wählen Sie ein anderes Produkt."

def select_product(s,p):
    if p["sku"] in s.get("variant_blocked",[]) or is_variant_parent(p):
        old_size=s.get("variant_size","") if p["sku"] in s.get("variant_family",[]) else ""
        remember_variants(s,[p],old_size)
        if old_size:
            return f'{p["name"]} ist ein Sammelartikel. Bitte nennen Sie die Artikelnummer der konkreten Größe.'
        return f'{p["name"]} ist als Produkt mit Varianten hinterlegt. Welche Packungsgröße möchten Sie? Eine eigene Artikelnummer mit Preis ist erforderlich.'
    reset_variants(s)
    s["selected"]=p["sku"];s["last_product"]=p["sku"];s["stage"]="quantity"
    s["product_choice"]=None;s["product_options"]=[]
    return f'{spoken_product_name(p)}, Artikelnummer {p["sku"]}, Einzelpreis {price_label(p).rstrip(".")}. Wie viele Stück möchten Sie bestellen?'

def information_reply(s,p,t):
    s["last_product"]=p["sku"]
    if re.search(r"zusätzlich|zusatz|weitere information",t):
        result=p["additional_info"] or "Keine zusätzlichen Informationen hinterlegt."
    elif re.search(r"beschreibung",t):
        result=p["description"] or "Keine Beschreibung hinterlegt."
    elif re.search(r"preis|kostet|kosten|teuer|netto|brutto|mwst",t):
        if is_variant_parent(p):
            result="Für dieses Variantenprodukt ist erst nach Auswahl einer konkreten Artikelnummer ein eindeutiger Preis verfügbar."
        elif re.search(r"netto|ohne mwst",t):
            result=("Der Nettopreis beträgt "+money(p["net_price_cents"])+" ohne MwSt." if p.get("net_price_cents") is not None else "Ein separater Nettopreis ist nicht hinterlegt.")
        else:result="Der Einzelpreis beträgt "+price_label(p).rstrip(".")+"."
    else:result=" ".join(x for x in (p["description"],p["additional_info"]) if x) or "Keine näheren Informationen hinterlegt."
    return read_information(s,spoken_product_name(p)+": "+result)

def clear_selection(s):
    if s["stage"] not in {"confirmation","name","name_edit","address","address_edit","note_choice","note_text"}:
        s["stage"]="product";s["selected"]=None
    s["product_choice"]=None;s["product_options"]=[]

def respond(c,tenant,call,s,message,model_faq=None):
    raw=message.strip();t=norm(raw);stage=s["stage"]
    if t in {"weiterlesen","weiter lesen","bitte weiterlesen","bitte weiter lesen","nächster abschnitt"} and s.get("info_remainder"):
        return read_information(s,s["info_remainder"])
    s["info_remainder"]=""
    products=all_products(c)
    selected=next((p for p in products if p["sku"]==s["selected"]),None)
    if t in {"bestellung abbrechen","bestellung verwerfen","warenkorb leeren"}:
        s.update(start_state()|{"turn":s["turn"],"last_reply":s["last_reply"]})
        return "Der Warenkorb wurde verworfen. Welches Produkt interessiert Sie?"
    if stage in {"product","quantity","more","confirmation"} and re.search(r"\b(?:versandkosten(?:pauschale|frei)?|mindestbestellwert|mindestwarenwert|mindestbestellung|lieferkosten|zustellkosten|versand und lieferung|kostenloser versand|versandkostenfrei|ab wann.*(?:versand|lieferung))\b",t):
        return shipping_policy(tenant)
    if stage=="confirmation":
        if t in CONFIRM:
            current={p["sku"]:p for p in products}
            if not s["cart"] or not valid_name(s["customer_name"]) or not valid_address(s["address"]) or not s["notes_decided"]:
                return "Die Bestellung ist noch nicht vollständig."
            missing=[i["sku"] for i in s["cart"] if i["sku"] not in current]
            if missing:
                s["cart"]=[i for i in s["cart"] if i["sku"] in current];s["stage"]="product"
                return "Ein Artikel ist nicht mehr im Sortiment: "+", ".join(missing)+". Bitte wählen Sie ein Produkt erneut."
            changed=False
            for i in s["cart"]:
                p=current[i["sku"]]
                if (i["price_cents"],i["name"])!=(p["price_cents"],p["name"]):
                    i.update(price_cents=p["price_cents"],name=p["name"],spoken_name=spoken_product_name(p));changed=True
            quote=bill(s["cart"],tenant)
            if problem:=minimum_message(quote):
                s["stage"]="more";s["quoted_bill"]=None;s["selected"]=None
                return problem
            if changed or s.get("quoted_bill")!=quote:
                return "Die Bestellkonditionen wurden aktualisiert. Bitte prüfen Sie erneut. "+summary(s,tenant)
            oid=uid()
            c.execute("INSERT INTO orders (id,tenant_id,call_id,customer_name,address,notes,total_cents,status,source,created,subtotal_cents,shipping_cents,minimum_order_cents,free_shipping_from_cents) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (oid,tenant["id"],call["id"],s["customer_name"],s["address"],s["notes"],quote["total_cents"],"received",call["provider"],int(time.time()),quote["subtotal_cents"],quote["shipping_cents"],quote["minimum_order_cents"],quote["free_shipping_from_cents"]))
            for i in s["cart"]:c.execute("INSERT INTO order_items VALUES (?,?,?,?,?)",(oid,i["sku"],i["name"],i["quantity"],i["price_cents"]))
            s.update(start_state()|{"turn":s["turn"],"last_reply":s["last_reply"]})
            return "Ihre Bestellung wurde verbindlich aufgenommen. Bestellnummer: "+oid[:8]+". Gesamtbetrag: "+money(quote["total_cents"])+". Vielen Dank!"
        if t in NAME_COMMANDS:
            s["stage"]="name_edit";return "Wie lautet der richtige Name?"
        if ADDRESS_ALIASES.get(t,t) in ADDRESS_COMMANDS:return address_edit_start(s,ADDRESS_ALIASES.get(t,t),"address_edit")
        if t in {"notiz ändern","notiz hinzufügen"}:return note_question(s,tenant)
        if t in NO:return "Die Bestellung ist noch nicht abgeschickt. Sie können Name, Adresse oder Notiz ändern oder Bestellung abbrechen sagen."
    if stage in {"name","name_edit"}:
        name=re.sub(r"^(?:mein name ist|ich heiße|ich heisse|auf den namen)\s+","",raw,flags=re.I).strip(" .,!?:")
        if not valid_name(name) or norm(name) in NAME_COMMANDS:return "Bitte nennen Sie Ihren Vor- und Nachnamen."
        s["customer_name"]=name
        if stage=="name_edit":s["stage"]="confirmation";return summary(s,tenant)
        s["stage"]="address";s["address_draft"]={};s["address_check"]="";return "Bitte nennen Sie zuerst Straße und Hausnummer. Sie können auch die vollständige Lieferadresse nennen."
    if stage in {"address","address_edit"}:
        return address_turn(s,tenant,raw,t,stage)
    if stage=="note_choice":
        if t in ADDRESS_COMMANDS:return address_edit_start(s,t,"address")
        if t in YES:s["stage"]="note_text";return "Welche Zustellwünsche oder Sonderwünsche soll ich notieren?"
        if t in NO:return record_note(s,tenant,"")
        if note:=affirmative_note(raw):return record_note(s,tenant,note)
        return "Bitte antworten Sie zuerst mit Ja oder Nein. "+tenant["note_prompt"]
    if stage=="note_text":
        if t in CONFIRM or t in YES or not t or len(raw)>500:return "Bitte nennen Sie den vollständigen Notiztext (maximal 500 Zeichen)."
        if t in NO:return record_note(s,tenant,"")
        return record_note(s,tenant,raw)
    # Resolve a suggested product explicitly before taking any quantity.
    choice=s.get("product_choice")
    options=s.get("product_options",[])
    # Resolve context questions BEFORE changing choice, options or family.
    # A size/price/description question must not be interpreted as a new name.
    size_question=bool(SIZE_QUESTION.fullmatch(t))
    info_question=bool(CONTEXT_INFO.fullmatch(t))
    family_products=[p for p in products if p["sku"] in s.get("variant_family",[])]
    if stage!="confirmation" and (size_question or info_question):
        reference=next((p for p in products if choice and p["sku"]==choice["sku"]),None)
        if not reference and not options:
            reference=(family_products[0] if len(family_products)==1 else None) or selected
            if not reference and not family_products:
                reference=next((p for p in products if p["sku"]==s.get("last_product")),None)
        if reference:
            return size_reply(s,reference,products) if size_question else information_reply(s,reference,t)
        if size_question and options:
            variants=[p for p in products if p["sku"] in options]
            details=[f'{", ".join(title_sizes(p).values())} (Artikel {p["sku"]})' for p in variants if title_sizes(p) and not is_variant_parent(p)]
            if details:return "Die folgenden Größen sind als einzelne Artikel hinterlegt: "+"; ".join(details)+". Welche Größe möchten Sie?"
        if options or family_products:
            return "Zu welcher Variante möchten Sie Informationen? Bitte nennen Sie den Namen oder die Artikelnummer."
        if size_question:
            return "Zu welchem Produkt möchten Sie die Größe wissen? Bitte nennen Sie den Produktnamen oder die Artikelnummer."
    if choice:
        p=next((p for p in products if p["sku"]==choice["sku"]),None)
        if p and is_variant_parent(p) and sizes(raw) and not tokens(raw):
            remember_variants(s,[p],raw)
            choice=None
        if t in YES and p and choice:
            s["product_choice"]=None
            return information_reply(s,p,choice["question"]) if choice.get("question") else select_product(s,p)
        if t in NO:
            clear_selection(s);s["last_product"]=None
            return "Welches Produkt meinen Sie? Nennen Sie bitte den Namen oder die Artikelnummer."
        if qty(raw) and not any(norm(p["sku"])==t for p in products):
            return "Bitte bestätigen Sie zuerst das vorgeschlagene Produkt mit Ja oder Nein."
        s["product_choice"]=None
    if options:
        if sizes(raw) and not tokens(raw):
            variants=[p for p in products if p["sku"] in options and not is_variant_parent(p) and sizes(raw)<=product_measurements(p).keys()]
            if len(variants)==1:
                p=variants[0]
                clear_selection(s);reset_variants(s)
                s["product_choice"]={"sku":p["sku"],"question":""}
                return f'Meinen Sie {spoken_product_name(p)}, Artikelnummer {p["sku"]}, für {price_label(p).rstrip(".")}? Bitte bestätigen Sie mit Ja oder Nein.'
            if not variants:return "Diese Größe ist unter den vorgeschlagenen Varianten nicht hinterlegt. Bitte nennen Sie eine angebotene Größe oder Artikelnummer."
            s["product_options"]=[p["sku"] for p in variants]
            return "Mehrere passende Varianten: "+"; ".join(spoken_product_name(p)+" (Artikel "+p["sku"]+")" for p in variants)+". Welche Artikelnummer möchten Sie?"
        # Ordinal selections refer only to the list actually read to the caller.
        ordinal={"erste":0,"die erste":0,"erster":0,"zweite":1,"die zweite":1,"zweiter":1,"dritte":2,"die dritte":2,"dritter":2,"vierte":3,"die vierte":3,"fünfte":4,"die fünfte":4}
        if t in ordinal and ordinal[t]<len(options):
            p=next((p for p in products if p["sku"]==options[ordinal[t]]),None)
            if p:return select_product(s,p)
        if t in YES or (qty(raw) and not any(norm(sku)==t for sku in options)):
            return "Bitte nennen Sie die gewünschte Variante oder Artikelnummer."
        if sizes(raw) and tokens(raw):
            global_match=lookup(raw,products)
            if not global_match.missing_size:
                within=[p for p in global_match.candidates if p["sku"] in options]
                if len(within)==1:
                    p=within[0]
                    clear_selection(s);reset_variants(s)
                    s["product_choice"]={"sku":p["sku"],"question":""}
                    return f'Meinen Sie {spoken_product_name(p)}, Artikelnummer {p["sku"]}, für {price_label(p).rstrip(".")}? Bitte bestätigen Sie mit Ja oder Nein.'
                if within:
                    s["product_options"]=[p["sku"] for p in within]
                    return "Mehrere passende Varianten: "+"; ".join(spoken_product_name(p)+" (Artikel "+p["sku"]+")" for p in within)+". Welche Artikelnummer möchten Sie?"
        s["product_options"]=[]
    # Quantity is only interpreted against a product already selected explicitly.
    if stage=="quantity" and selected and (n:=qty(raw)) and not choice and not options:
        return add_item(s,selected,n)
    match=lookup(raw,products)
    matched=match.candidates
    families=[p for p in products if p["sku"] in s.get("variant_family",[])]
    code=article_code(raw)
    if stage!="confirmation" and families and sizes(raw) and not tokens(raw):
        # Keep the chosen product family across size-only turns.
        requested=sizes(raw)
        matched=[p for p in products if not is_variant_parent(p) and requested<=product_measurements(p).keys()
                 and any(related_variant(f,p) for f in families)]
        if not matched:return missing_variant(s,families,raw)
        s["variant_size"]=raw
        match=Match(matched,approximate=True)
    elif stage!="confirmation" and families and code:
        if not matched:
            return f"Artikelnummer {code} ist nicht im importierten Sortiment hinterlegt. Bitte nennen Sie eine hinterlegte Variantenartikelnummer oder ein anderes Produkt."
        # An exact SKU is authoritative, but never silently substitute a
        # different size or product while a variant is being requested.
        requested=sizes(s.get("variant_size",""))
        if any(not any(related_variant(f,p) or f["sku"]==p["sku"] for f in families)
               or (requested and not requested<=product_measurements(p).keys() and not is_variant_parent(p))
               for p in matched):
            reset_variants(s)
            clear_selection(s)
            if len(matched)==1:
                p=matched[0]
                s["product_choice"]={"sku":p["sku"],"question":""}
                return f'Artikelnummer {p["sku"]} gehört zu {p["name"]}. Möchten Sie stattdessen diesen Artikel? Bitte bestätigen Sie mit Ja oder Nein.'
    elif matched and not match.missing_size:
        reset_variants(s)
    if match.missing_size:
        clear_selection(s);s["last_product"]=None
        return missing_variant(s,matched,raw)
    if stage!="confirmation" and code and not matched and stage!="quantity":
        return f"Artikelnummer {code} ist nicht im importierten Sortiment hinterlegt. Bitte prüfen Sie die Artikelnummer."
    is_info=bool(INFO.search(t))
    # A previous product must not be substituted for an unknown explicitly named item.
    if is_info and not matched:
        last=next((p for p in products if p["sku"]==s.get("last_product")),None)
        followup=info_question
        if last and followup:return information_reply(s,last,t)
    if is_info and not matched:return "Zu welchem Produkt möchten Sie Informationen? Bitte nennen Sie Produktname oder Artikelnummer."
    if len(matched)>1:
        clear_selection(s)
        s["last_product"]=None
        shown=matched[:5]
        if stage!="confirmation" and not is_info:s["product_options"]=[p["sku"] for p in shown]
        return "Mehrere passende Produkte: "+"; ".join(spoken_product_name(p)+" (Artikel "+p["sku"]+")" for p in shown)+". Welche Variante meinen Sie? Bitte nennen Sie die Größe, den Namen oder die Artikelnummer."
    if matched and match.approximate:
        p=matched[0]
        if stage=="confirmation" and not is_info:return "Bitte bestätigen oder korrigieren Sie Ihre Bestellung. "+summary(s,tenant)
        clear_selection(s);s["last_product"]=None
        s["product_choice"]={"sku":p["sku"],"question":t if is_info else ""}
        return f'Meinen Sie {spoken_product_name(p)}, Artikelnummer {p["sku"]}? Bitte bestätigen Sie mit Ja oder Nein.'
    if is_info and matched:return information_reply(s,matched[0],t)
    if stage=="confirmation":return "Bitte bestätigen oder korrigieren Sie Ihre Bestellung. "+summary(s,tenant)
    if (stage=="more" and t in NO) or (stage in {"product","more"} and s["cart"] and t in {"zur kasse","fertig","bestellung abschließen"}):
        quote=bill(s["cart"],tenant)
        if problem:=minimum_message(quote):
            s["stage"]="more";s["selected"]=None;s["quoted_bill"]=None
            return problem
        if valid_name(s["customer_name"]) and valid_address(s["address"]) and s["notes_decided"]:
            s["stage"]="confirmation";return summary(s,tenant)
        s["stage"]="name";return "Auf welchen vollständigen Namen darf ich die Bestellung aufnehmen?"
    if stage=="more" and t in YES:s["stage"]="product";return "Welches weitere Produkt möchten Sie bestellen?"
    if not matched and t in {"dieses produkt bestellen","das produkt bestellen","das möchte ich bestellen","ich möchte das bestellen"}:
        matched=[p for p in products if p["sku"]==s.get("last_product")]
    if len(matched)==1:return select_product(s,matched[0])
    if t in {"bestellen","ich möchte bestellen","eine bestellung","ich möchte eine bestellung aufgeben"}:return "Welches Produkt möchten Sie bestellen? Nennen Sie den Namen oder die Artikelnummer."
    if stage=="quantity":return "Bitte nennen Sie eine Anzahl von 1 bis 100 Stück."
    if stage=="more":return "Bitte nennen Sie ein weiteres Produkt oder antworten Sie Nein, um die Bestellung abzuschließen."
    # Exact FAQ only, never infer products, prices or orders from free-form FAQs.
    faq=next((f for f in c.all("SELECT question,answer FROM faqs") if norm(f["question"])==t),None)
    if faq:return faq["answer"]
    return "Dieses Produkt konnte ich nicht eindeutig finden. Bitte nennen Sie den vollständigen Produktnamen oder die Artikelnummer."

