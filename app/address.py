"""Incremental German-speaking delivery-address capture, not postal validation."""
import re
import unicodedata

DIGITS={"null":"0","eins":"1","ein":"1","zwei":"2","drei":"3","vier":"4","fünf":"5","fuenf":"5","sechs":"6","sieben":"7","acht":"8","neun":"9"}
DIGIT_TOKEN=r"(?:[0-9]+|"+"|".join(DIGITS)+r")"
POSTAL_START=re.compile(r"^(?:(?:postleitzahl|plz)(?:\s+ist)?\s*[:.,-]?\s*)?(?:[ad]-\s*)?",re.I)
CODE=re.compile(r"^("+DIGIT_TOKEN+r"(?:[\s.,-]+"+DIGIT_TOKEN+r")*)(?!\w)",re.I)
HOUSE=r"\d{1,5}[a-zA-Z]?(?:[/\-]\d{1,5}[a-zA-Z]?){0,3}"
LETTERS=re.compile(r"[^\W\d_]",re.UNICODE)
COMMANDS={"ja","nein","danke","bitte","ja bitte","nein danke","bestellung bestätigen","reservierung bestätigen","weiter","fertig","adresse ändern","ort ändern","postleitzahl ändern","straße ändern","strasse ändern","weiß ich nicht","weiss ich nicht"}

def clean(value):
    return " ".join(unicodedata.normalize("NFKC",value).split()).strip()

def is_city(value):
    value=value.strip(" ,.;!?")
    return (2<=len(value)<=100 and value.casefold() not in COMMANDS and
            bool(re.fullmatch(r"[^\W\d_]+(?:[ .’'-]+[^\W\d_]+)*",value,re.UNICODE)) and
            not re.search(r"\b(?:bestätigen|ändern|abbrechen|bestellung|bitte|danke)\b",value,re.I))

def postal_city(value):
    """Recognize grouped or spoken postal digits. Never guess missing digits."""
    value=clean(value).strip(" ,.;")
    value=POSTAL_START.sub("",value,count=1)
    match=CODE.match(value)
    if not match:return None,None
    groups=re.findall(DIGIT_TOKEN,match[1].casefold())
    if not groups:return None,None
    digits=[DIGITS.get(g,g) for g in groups]
    # A four/five-digit group is valid alone. Mixed groups such as 9.2020
    # are ambiguous STT (possibly a year); do not change them into a postcode.
    if len(digits)>1 and any(len(g)>3 for g in digits):return None,None
    code="".join(digits)
    if not re.fullmatch(r"[0-9]{4,5}",code):return None,None
    tail=value[match.end():].strip(" ,.;!?")
    tail=re.sub(r"^(?:ort|stadt)(?:\s+ist)?\s*[:.,-]?\s+","",tail,flags=re.I)
    return code,tail if tail and is_city(tail) else None

def street_capture(value):
    """Return recognized street/house and remaining unparsed text, or None."""
    value=clean(value).strip(" ,.;!?")
    value=re.sub(r"^(?:meine adresse (?:ist|lautet)|lieferadresse(?: ist)?|straße und hausnummer(?: ist)?|strasse und hausnummer(?: ist)?)\s*[:.,-]?\s+","",value,flags=re.I)
    options=[]
    if not value or len(value)>300:return None
    # Try each house-number boundary. Street names can themselves contain digits.
    for i in range(len(value)):
        if i and value[i-1]!=" ":continue
        # Searching by explicit numeric token avoids slicing away the street name.
        if not value[i].isdigit():continue
        street=value[:i].strip(" ,.;")
        suffix=value[i:]
        m=re.match(HOUSE+r"(?=$|[\s.,;])",suffix)
        if not m or not LETTERS.search(street) or len(street)>120:continue
        # Address components must not be a command or contain arbitrary delimiters.
        if street.casefold() in COMMANDS or not re.fullmatch(r"[\w .’'/-]+",street,re.UNICODE):continue
        # Do not mistake a later postal code for a house number after a complete address.
        if re.search(r"\d+\s*[,.;]\s*\d",street) or re.search(r"\d$",street):continue
        tail=suffix[m.end():].strip(" ,.;")
        house=m[0]
        code,city=postal_city(tail) if tail else (None,None)
        score=3 if code and city else 2 if code else 1 if not tail else 0
        options.append((score,i,street+" "+house,tail))
    if not options:return None
    # A complete parsed address wins. Otherwise prefer the first plausible
    # house boundary so an ambiguous PLZ is not absorbed into the street.
    best=max(options,key=lambda item:(item[0],-item[1]))
    return best[2],best[3]

def empty_address():
    return {"street":"","postal_code":"","city":""}

def format_address(parts):
    return f'{parts["street"]}, {parts["postal_code"]} {parts["city"]}'

def parse_address(value):
    captured=street_capture(value)
    if not captured:return None
    street,tail=captured
    code,city=postal_city(tail)
    if not code or not city:return None
    return {"street":street,"postal_code":code,"city":city}

def valid_address(value):
    return isinstance(value,str) and 10<=len(value)<=300 and parse_address(value) is not None

def capture_address(draft,message):
    """Update only supplied components. Full address restatement is supported."""
    raw=clean(message)
    if not raw or len(raw)>300 or raw.casefold().strip(" .!?") in COMMANDS:return draft
    code,city=postal_city(raw)
    if code:
        if draft["street"]:
            draft["postal_code"]=code
            if city:draft["city"]=city
        return draft
    found=street_capture(raw)
    if found:
        street,tail=found
        # A street-only correction retains existing locality; when a caller
        # restates a different full address, replace its postal fields too.
        if tail:
            code,city=postal_city(tail)
            if code:
                draft["postal_code"]=code
                draft["city"]=city or (draft["city"] if street==draft["street"] else "")
            else:
                draft["postal_code"]="";draft["city"]=""
        draft["street"]=street
        return draft
    if not draft["street"]:return draft
    if not draft["postal_code"]:return draft
    city=re.sub(r"^(?:ort|stadt)(?:\s+ist)?\s*[:.,-]?\s+","",raw,flags=re.I).strip(" ,.;!?")
    if is_city(city):draft["city"]=city
    return draft

def next_address_question(parts):
    if not parts["street"]:return "Bitte nennen Sie zuerst Straße und Hausnummer. Danach brauche ich noch Postleitzahl und Ort."
    if not parts["postal_code"]:return f'Straße und Hausnummer: {parts["street"]}. Wie lautet Ihre Postleitzahl? Sie können die Ziffern einzeln sprechen.'
    if not parts["city"]:return f'Postleitzahl {parts["postal_code"]} erfasst. Wie lautet der Ort?'
    return None
