"""Normalisation helpers so that 'N Blanchard St.' == 'North Blanchard Street'."""
import re

STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA", "colorado": "CO",
    "connecticut": "CT", "delaware": "DE", "district of columbia": "DC", "florida": "FL", "georgia": "GA",
    "hawaii": "HI", "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD", "massachusetts": "MA",
    "michigan": "MI", "minnesota": "MN", "mississippi": "MS", "missouri": "MO", "montana": "MT",
    "nebraska": "NE", "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM",
    "new york": "NY", "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC", "south dakota": "SD",
    "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA",
    "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}
SUFFIX = {
    "street": "st", "str": "st", "avenue": "ave", "av": "ave", "road": "rd", "drive": "dr", "boulevard": "blvd",
    "lane": "ln", "court": "ct", "parkway": "pkwy", "highway": "hwy", "place": "pl", "circle": "cir",
    "terrace": "ter", "trail": "trl", "square": "sq", "center": "ctr", "route": "rte", "expressway": "expy",
    "freeway": "fwy", "turnpike": "tpke", "crossing": "xing", "point": "pt", "mount": "mt",
}
DIRS = {"north": "n", "south": "s", "east": "e", "west": "w",
        "northeast": "ne", "northwest": "nw", "southeast": "se", "southwest": "sw"}
ORDINALS = {"first": "1st", "second": "2nd", "third": "3rd", "fourth": "4th", "fifth": "5th"}
UNIT_RE = re.compile(r"(?:\b(?:suite|ste|unit|apt|bldg|building|room|rm|floor|fl)\b\.?|#)\s*[\w-]+", re.I)
CORE_STOP = {
    "bellhaven", "of", "the", "at", "and", "a", "senior", "living", "assisted", "memory", "care", "support",
    "nursing", "rehabilitation", "rehab", "short", "term", "center", "centre", "community", "communities",
    "healthcare", "health", "home", "homes", "residence", "residences", "llc", "inc", "facility", "snf", "alf",
    "skilled", "village", "campus",
}
FULL_ADDR = re.compile(r"^(.+?),\s*([^,]+?),\s*([A-Za-z]{2})\.?,?\s+(\d{5})(?:-\d{4})?$")
CSZ = re.compile(r"^(.+?),\s*([A-Za-z]{2})\.?,?\s+(\d{5})(?:-\d{4})?$")


def clean(s):
    return re.sub(r"\s+", " ", str(s if s is not None else "")).strip()


def norm_text(s):
    s = clean(s).lower().replace("&", " and ").replace("'", "")
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_street(s):
    s = UNIT_RE.sub(" ", clean(s).lower())
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    toks = []
    for t in s.split():
        t = DIRS.get(t, t)
        t = SUFFIX.get(t, t)
        t = ORDINALS.get(t, t)
        toks.append(t)
    return " ".join(toks)


def house_number(norm):
    m = re.match(r"\s*(\d+[a-z]?)\b", norm or "")
    return m.group(1) if m else ""


def norm_zip(s):
    d = re.sub(r"\D", "", clean(s))
    return d[:5] if len(d) >= 5 else ""


def norm_phone(s):
    d = re.sub(r"\D", "", clean(s))
    if len(d) == 11 and d.startswith("1"):
        d = d[1:]
    return d if len(d) >= 7 else ""


def norm_state(s):
    s = clean(s)
    if len(s) == 2:
        return s.upper()
    return STATES.get(s.lower(), s.upper())


def norm_city(s):
    return norm_text(s)


def core_name(s):
    return " ".join(t for t in norm_text(s).split() if t not in CORE_STOP)


def parse_money(v):
    if v is None or v == "":
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    neg = s.startswith("(") and s.endswith(")")
    s = re.sub(r"[^0-9.\-]", "", s)
    try:
        val = float(s) if s not in ("", "-", ".") else 0.0
    except ValueError:
        return 0.0
    return -val if neg else val


def care_list(v):
    if v is None:
        return []
    items = v if isinstance(v, (list, tuple)) else re.split(r"[,;|/\n]", str(v))
    return [clean(i) for i in items if clean(i)]


def care_canon(item):
    """Map one care label to the CRM's wording (see config.CARE_MAP)."""
    import config as C
    return C.CARE_MAP.get(clean(item).lower(), clean(item))


def care_set(v):
    return {norm_text(care_canon(i)) for i in care_list(v)}


def parse_full_address(s):
    """'1800 N Blanchard St, Findlay, OH 45840' -> (street, city, state, zip) or None."""
    m = FULL_ADDR.match(clean(s))
    return m.groups() if m else None
