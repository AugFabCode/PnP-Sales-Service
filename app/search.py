"""Conservative tenant-catalog matching for conversational German speech.

Approximate matches are suggestions, never an implicit selection. A catalog
record with no explicit size in its name cannot be sold as a requested size.
Descriptions are information, not variant/price mappings.
"""
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from difflib import SequenceMatcher

STOP=set("ich hätte hat haben wurde würde möchte moechte gern gerne bitte brauche benötige benoetige suche will kaufen bestellen bestellung ein einmal einmalig eine einen den die das der dem des von für fuer zum zur zu mit auf welche welcher welches was wie viel kostet kosten preis nettopreis bruttopreis netto brutto mwst beschreibung produktbeschreibung information informationen zusatzinformationen details erzählen vorlesen nennen sie mir kannst du können gelesen mehr weitere zusätzliche und oder artikel artikelnummer produkt".split())
ALIASES={"klassik":"classic","klassic":"classic","colour":"color","kolor":"color"}
DIGITS={"null":"0","eins":"1","ein":"1","zwei":"2","drei":"3","vier":"4","fünf":"5","sechs":"6","sieben":"7","acht":"8","neun":"9"}
UNITS={"kg":("mass",1000),"kilo":("mass",1000),"kilogramm":("mass",1000),"g":("mass",1),"gramm":("mass",1),
       "l":("volume",1000),"liter":("volume",1000),"ml":("volume",1),"milliliter":("volume",1),
       "m":("length",1000),"meter":("length",1000),"cm":("length",10),"zentimeter":("length",10),"mm":("length",1),"millimeter":("length",1)}
SIZE=re.compile(r"(?<![^\W_])((?:0|[1-9]\d*)(?:[.,]\d+)?)[\s_-]*("+"|".join(sorted(UNITS,key=len,reverse=True))+r")(?![^\W_])",re.I)

def normalize(text):
    return " ".join(re.findall(r"\w+",unicodedata.normalize("NFKC",text).casefold()))

def fold(text):
    return "".join(c for c in unicodedata.normalize("NFKD",text.casefold()) if not unicodedata.combining(c))

def sizes(text):
    found=[]
    for m in SIZE.finditer(text.casefold()):
        kind,factor=UNITS[m[2]]
        found.append((kind,Decimal(m[1].replace(",","."))*factor))
    return frozenset(found)

def product_measurements(product):
    name=product["name"]
    result={key:f"{m[1]} {m[2].lower()}" for m in SIZE.finditer(name) for key in sizes(m[0])}
    # Some shop slugs drop the decimal comma, e.g. 08-kg. Do not infer the
    # value from that slug alone. Only use a single explicit package/yield
    # mention in the variant's description that corroborates the exact value.
    if not result and " - " in name:
        suffix=name.rsplit(" - ",1)[1]
        m=re.match(r"0([0-9]+)[_-](kg|g|l|ml)(?=[_-]|$)",suffix,re.I)
        if m:
            kind,factor=UNITS[m[2].lower()]
            wanted=(kind,Decimal("0."+m[1])*factor)
            stated={}
            description=product.get("description","")
            for item in SIZE.finditer(description):
                if re.match(r"\s*(?:=|für ca\.)",description[item.end():],re.I):
                    for key in sizes(item[0]):stated[key]=f"{item[1]} {item[2].lower()}"
            if set(stated)=={wanted}:result[wanted]=stated[wanted]
    return result

def spoken_product_name(product):
    """Render a known package slug naturally; keep original catalog data."""
    name=product["name"]
    if " - " not in name:return name
    base,slug=name.rsplit(" - ",1)
    normalized=re.sub(r"[_-]+"," ",slug).strip()
    m=re.fullmatch(r"\d+(?:[.,]\d+)? (?:kg|g|l|ml|m|cm|mm)(?: (\d+) wg)?",normalized,re.I)
    measurements=product_measurements(product)
    if not m or len(measurements)!=1:return name
    label=next(iter(measurements.values()))
    return f"{base}, {label}"+(f", {m[1]} Waschgänge" if m[1] else "")

def tokens(text):
    # Measurement is compared separately. Numerals such as 4/5-Naht remain.
    subject=normalize(SIZE.sub(" ",text).replace("_"," "))
    # Common STT segmentations/spellings; apply equally to catalog and query.
    subject=re.sub(r"\b(?:rein|rhein|rain|rehn)\s*(?:macher|machen)\b","reinmacher",subject)
    words=subject.split()
    return [fold(ALIASES.get(w,w)) for w in words if w not in STOP and fold(w) not in STOP]

def sku_key(value):
    return "".join(normalize(value).split())

def article_code(message):
    """Recognize an article number without guessing digits or stripping zeros."""
    if sizes(message):return ""
    q=normalize(message)
    explicit=re.fullmatch(r"(?:artikelnummer|artikel nr|artikel) (.+)",q)
    parts=(explicit[1] if explicit else q).split()
    if parts and all(x in DIGITS or x.isdigit() for x in parts):
        return "".join(DIGITS.get(x,x) for x in parts)
    if explicit and parts and any(ch.isdigit() for ch in explicit[1]):
        return sku_key(explicit[1])
    if re.fullmatch(r"[a-z]+ ?[0-9]+",q):return sku_key(q)
    return ""

def related_variant(parent, product):
    # A size alone must not switch product families. Allow a full or shortened
    # name only when the ordered canonical name tokens form a shared prefix.
    a,b=tokens(parent["name"]),tokens(product["name"])
    common=min(len(a),len(b))
    return common>=2 and a[:common]==b[:common]

@dataclass
class Match:
    candidates:list
    approximate:bool=False
    missing_size:bool=False

def lookup(message,products):
    q=normalize(message)
    requested=sizes(message)
    # Exact SKU in isolation, explicitly introduced, or after only filler words.
    # No approximate SKU matches. A measurement is never an article number.
    explicit=re.search(r"\b(?:artikelnummer|artikel nr|artikel)\s+(.+)$",q)
    sku_text=explicit[1] if explicit else " ".join(tokens(message))
    spoken=sku_text.split()
    if spoken and all(x in DIGITS or x.isdigit() for x in spoken):
        sku_text="".join(DIGITS.get(x,x) for x in spoken)
    if not requested:
        # Preserve raw exact punctuation/leading zeroes first; compact spoken
        # alphanumeric codes are considered only if no exact SKU exists.
        exact_sku=[p for p in products if q==normalize(p["sku"]) or sku_text==normalize(p["sku"])]
        if exact_sku:return Match(exact_sku)
        key=sku_key(sku_text)
        if key and any(ch.isdigit() for ch in key):
            by_code=[p for p in products if key==sku_key(p["sku"])]
            if by_code:return Match(by_code)
        if article_code(message):return Match([])
    exact=[p for p in products if q==normalize(p["name"])]
    if exact:return Match(exact)
    utterance=tokens(message)
    compact="".join(utterance)
    if not compact or len(compact)>200:return Match([])
    # Compare canonical name fragments, handling separated compound nouns.
    # Distinguishing non-measurement numerals may not silently change.
    numbers=set(re.findall(r"\d+",compact))
    good=[];missing=[]
    for product in products:
        name=product["name"]
        words=tokens(name)
        candidate="".join(words)
        if not candidate or not numbers<=set(re.findall(r"\d+",candidate)):continue
        if compact==candidate:score=1.0
        elif len(compact)>=5 and compact in candidate:score=.95
        elif len(compact)>=6 and all(len(w)>=3 and w in candidate for w in utterance):score=.91
        elif len(compact)>=7 and len(candidate)>=7:
            # Compare a complete name or a sufficiently long, nearly identical
            # prefix; e.g. a one-character speech error in a compound noun.
            full=SequenceMatcher(None,compact,candidate,autojunk=False).ratio() if min(len(compact),len(candidate))/max(len(compact),len(candidate))>=.75 else 0
            prefix=SequenceMatcher(None,compact,candidate[:len(compact)],autojunk=False).ratio() if len(candidate)>len(compact) else 0
            score=max(full if full>=.86 else 0,prefix if prefix>=.90 else 0)
            if not score:continue
        else:continue
        if requested and not requested<=product_measurements(product).keys():
            missing.append((score,product));continue
        good.append((score,product))
    def ranked(items):
        if not items:return []
        best=max(score for score,_ in items)
        return [p for score,p in sorted(items,key=lambda item:(-item[0],item[1]["name"],item[1]["sku"])) if score>=best-.06 and (best<.95 or score>=.95)]
    if good:
        hits=ranked(good)
        # Exact (non-approximate) full name within a sentence only if normalized
        # raw subject is identical to the raw name, not merely folded/phonetic.
        direct=[p for p in hits if normalize(" ".join(w for w in q.split() if w not in STOP))==normalize(" ".join(w for w in normalize(p["name"]).split() if w not in STOP))]
        if direct and not requested:return Match(direct)
        return Match(hits,approximate=True)
    return Match(ranked(missing),approximate=True,missing_size=bool(missing))
