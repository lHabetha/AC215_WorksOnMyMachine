"""Address normalising and parsing for assessor mode (docs/assessor/CONTRACT.md). Pure Python, no dependencies: the
release builder (experiments/ma-assessor/build_release.py) uses it to index the assessor records, the API
(earthgrep.assessor.store) uses it to read what people type. Both sides go through the same functions, so the keys
agree by construction.

What the MassGIS Level 3 records look like (15 Cape Cod towns, checked against all 182,804 records):

- SITE_ADDR = number [-unit] street [, village]. Barnstable alone ends with its village ("52 BRIDLE PATH, MARSTON
  MILLS") and some of its streets carry two names and a village hint in brackets ("MAIN ST./RTE 6A(W.BARN.)").
- Units and ranges hide in the number: "446-U1", "14-3-B", "61-U-42", "174-J113", "80-M", "150B" (units);
  "1936-1942", "14 &16", "927 -935" (ranges). Yarmouth has 663 records without a number; 10,700 records use 0.
- Units also sit in the street: "#B1", "UNIT 3", "- UNIT 1", ", LOT 3". Qualifiers: "OFF", "REAR", "(OFF)".
- Dennis ends every street with a village code (DE, ED, WD, SD, DP); the caller passes such codes in (`codes`), this
  module knows no town.
- Spelling varies inside the data and between data and people: ST/STREET, SAINT/ST, NORTH/N/NO, CAPT/CAPTAIN/CAP'N,
  RTE/ROUTE/RT/MA-28, EXT/EXTENSION, FIRST/1ST, apostrophes (PHINNEY'S, backticks in Dennis), double spaces.

Keys:
- `street_key`: canonical tokens of a street name (suffixes, directions, routes, ordinals, saints unified; units,
  qualifiers, bracket hints and village codes removed), space separated. Equal keys = same street name.
- `street_core`: the key without its suffix words (RD, ST, ...), for people who leave the suffix out or get it wrong.
- `loose`: tokens with a trailing S dropped (MARSTONS = MARSTON, PHINNEYS = PHINNEY), used for matching only.
- `place_key`: the loose key of a town or village name.
"""

import re
from dataclasses import dataclass, field

# ---- vocabulary ------------------------------------------------------------------------------------------------------

# Street type words -> one canonical form (USPS Publication 28 abbreviations where they exist), plus the spellings
# seen in the 15 towns' records (CIRC, CR, TERR, HGHWY, HGW, LNDG, PND, PTH, WY, AV).
SUFFIXES: dict[str, str] = {
    "STREET": "ST", "ST": "ST", "STR": "ST",
    "ROAD": "RD", "RD": "RD",
    "AVENUE": "AVE", "AVE": "AVE", "AV": "AVE", "AVN": "AVE",
    "LANE": "LN", "LN": "LN",
    "DRIVE": "DR", "DR": "DR", "DRV": "DR",
    "CIRCLE": "CIR", "CIR": "CIR", "CIRC": "CIR", "CR": "CIR", "CRCL": "CIR",
    "COURT": "CT", "CT": "CT", "CRT": "CT",
    "WAY": "WAY", "WY": "WAY",
    "PLACE": "PL", "PL": "PL",
    "TERRACE": "TER", "TERR": "TER", "TER": "TER",
    "TRAIL": "TRL", "TRL": "TRL", "TR": "TRL",
    "HIGHWAY": "HWY", "HWY": "HWY", "HGHWY": "HWY", "HGW": "HWY", "HWAY": "HWY",
    "BOULEVARD": "BLVD", "BLVD": "BLVD",
    "PARKWAY": "PKWY", "PKWY": "PKWY",
    "EXTENSION": "EXT", "EXT": "EXT", "EXTN": "EXT",
    "LANDING": "LNDG", "LNDG": "LNDG", "LDG": "LNDG",
    "POINT": "PT", "PT": "PT",
    "PATH": "PATH", "PTH": "PATH",
    "SQUARE": "SQ", "SQ": "SQ",
    "HEIGHTS": "HTS", "HTS": "HTS",
    "CROSSING": "XING", "XING": "XING",
    "POND": "POND", "PND": "POND",
    "HOLLOW": "HOLW", "HOLW": "HOLW",
    "RIDGE": "RDG", "RDG": "RDG",
    "ISLAND": "IS", "ISLE": "IS",
    "CARTWAY": "CARTWAY",
    "ROW": "ROW", "RUN": "RUN", "WALK": "WALK", "BEND": "BEND", "LOOP": "LOOP", "CLOSE": "CLOSE",
    "PARK": "PARK", "COVE": "COVE", "KNOLL": "KNOLL", "TRACE": "TRACE", "MEWS": "MEWS",
}  # fmt: skip
# The canonical suffixes that end a street name (the core drops them). POND, ISLAND, PARK, COVE... are names as often
# as types ("MILL POND"), so they stay in the core.
TYPE_WORDS = frozenset({"ST", "RD", "AVE", "LN", "DR", "CIR", "CT", "WAY", "PL", "TER", "TRL", "HWY", "BLVD", "PKWY",
                        "EXT", "LNDG", "PATH", "SQ", "XING", "CARTWAY", "ROW", "RUN", "WALK", "LOOP"})  # fmt: skip
DIRECTIONS = {"NORTH": "N", "N": "N", "NO": "N", "SOUTH": "S", "S": "S", "SO": "S", "EAST": "E", "E": "E",
              "WEST": "W", "W": "W", "NE": "NE", "NW": "NW", "SE": "SE", "SW": "SW", "NORTHEAST": "NE",
              "NORTHWEST": "NW", "SOUTHEAST": "SE", "SOUTHWEST": "SW"}  # fmt: skip
WORDS = {"CAPTAIN": "CAPT", "CAPT": "CAPT", "CAPN": "CAPT", "CPT": "CAPT", "MOUNT": "MT", "MT": "MT", "FORT": "FT",
         "FT": "FT", "SAINT": "SAINT", "AND": "AND", "&": "AND", "DOCTOR": "DR", "UNCLE": "UNCLE"}  # fmt: skip
ROUTE_WORDS = frozenset({"ROUTE", "RTE", "RT"})
ROUTE_PREFIXES = frozenset({"MA", "US", "SR", "STATE"})  # "MA-28", "US 6", "SR 28", "STATE ROUTE 28" (before a number)
ORDINALS = {"FIRST": "1ST", "SECOND": "2ND", "THIRD": "3RD", "FOURTH": "4TH", "FIFTH": "5TH", "SIXTH": "6TH",
            "SEVENTH": "7TH", "EIGHTH": "8TH", "NINTH": "9TH", "TENTH": "10TH", "ELEVENTH": "11TH",
            "TWELFTH": "12TH"}  # fmt: skip
QUALIFIERS = frozenset({"OFF", "REAR", "REARLAND"})
# Canonical abbreviations -> full words, for a second matching form ("W MAIN" ~ "WEST MAIN" ~ typo "WET MAIN")
EXPAND = {"N": "NORTH", "S": "SOUTH", "E": "EAST", "W": "WEST", "NE": "NORTHEAST", "NW": "NORTHWEST",
          "SE": "SOUTHEAST", "SW": "SOUTHWEST", "CAPT": "CAPTAIN", "MT": "MOUNT", "FT": "FORT"}  # fmt: skip
EXPAND.update({v: k for k, v in ORDINALS.items()})
EXPAND.update({"RDG": "RIDGE", "IS": "ISLAND", "PT": "POINT", "HOLW": "HOLLOW", "LNDG": "LANDING", "XING": "CROSSING",
               "HTS": "HEIGHTS", "SQ": "SQUARE", "PKWY": "PARKWAY"})  # fmt: skip
UNIT_WORDS = frozenset({"UNIT", "APT", "APARTMENT", "STE", "SUITE", "LOT", "BLDG", "UN", "#", "NO"})
STATE_WORDS = frozenset({"MA", "MASS", "MASSACHUSETTS", "USA", "US"})

_ORDINAL_RX = re.compile(r"^(\d+)(ST|ND|RD|TH)$")
_ZIP_RX = re.compile(r"^\d{5}(?:-\d{4})?$|^\d{9}$")
_RANGE_RX = re.compile(r"^(\d+)\s*(?:-|&|\bAND\b|\bTO\b|/)\s*(\d+)([A-Z]?)$")
_NUM_RX = re.compile(r"^(\d+)\s*([A-Z]{0,2})$")  # "150B", "54A", "12 A" -> number + letter unit
_NUM_UNIT_RX = re.compile(r"^(\d+)\s*-\s*([A-Z0-9][A-Z0-9-]*)$")  # "446-U1", "14-3-B", "61-U-42", "80-M"
_UNIT_TAIL_RX = re.compile(
    r"\s*(?:,|-)?\s*(?:#\s*([A-Z0-9][A-Z0-9&-]*)|\b(?:UNIT|APT|STE|SUITE|LOT|BLDG)\b\s*#?\s*([A-Z]?[0-9][A-Z0-9&-]*|[A-Z]))\s*$"
)
_RANGE_MAX_SPAN = 40  # "927-935" is a range; "14-3" (3 < 14) and "1-77" are units


def _clean(text: str) -> str:
    """Upper case, one space between words, apostrophes and backticks dropped (PHINNEY'S -> PHINNEYS)."""
    t = text.upper().replace("’", "").replace("`", "").replace("'", "").replace("‘", "")  # noqa: RUF001
    return re.sub(r"\s+", " ", t).strip()


def _split_words(text: str) -> list[str]:
    """Words of a street text: dots, slashes, hyphens, commas and other marks become spaces; '&' and '#' stay words;
    route numbers glued to their word are cut apart (RTE132 -> RTE 132, MA-28 -> MA 28)."""
    t = _clean(text)
    t = re.sub(r"\b(ROUTE|RTE|RT)(\d)", r"\1 \2", t)
    t = t.replace("&", " & ").replace("#", " # ")
    t = re.sub(r"[^A-Z0-9&# ]+", " ", t)
    return t.split()


def canonical_tokens(words: list[str]) -> list[str]:
    """Words of a street name -> canonical tokens (see the module docstring). Position matters for ST: first word of
    a longer name = SAINT ("ST CATHERINE AVE"), elsewhere = STREET."""
    out: list[str] = []
    n = len(words)
    for i, w in enumerate(words):
        nxt = words[i + 1] if i + 1 < n else ""
        if w == "ST" and i == 0 and n > 1 and not (n == 2 and nxt in DIRECTIONS):
            out.append("SAINT")
        elif w in ROUTE_WORDS:
            out.append("RTE")
        elif w in ROUTE_PREFIXES and nxt[:1].isdigit():
            if not (out and out[-1] == "RTE"):
                out.append("RTE")
        elif w == "ROUTE" or (w == "STATE" and nxt in ROUTE_WORDS):
            continue
        elif w in ORDINALS:
            out.append(ORDINALS[w])
        elif w in WORDS:
            out.append(WORDS[w])
        elif w in SUFFIXES:
            out.append(SUFFIXES[w])
        elif w in DIRECTIONS and n > 1:
            out.append(DIRECTIONS[w])
        else:
            out.append(w)
    # "RTE RTE 6" (MA ROUTE 6) -> "RTE 6"
    return [t for i, t in enumerate(out) if not (t == "RTE" and i + 1 < len(out) and out[i + 1] == "RTE")]


def loose(token: str) -> str:
    """Matching form of one token: a trailing S dropped from words of 4+ letters (MARSTONS ~ MARSTON)."""
    return token[:-1] if len(token) >= 4 and token.endswith("S") and not token[-2].isdigit() else token


def core_tokens(tokens: list[str]) -> list[str]:
    """A street's tokens without type words (RD, ST, ...) and without a direction before or after them; a name made
    only of such words keeps them ("E ST" stays)."""
    core = [t for t in tokens if t not in TYPE_WORDS]
    return core or tokens


@dataclass(frozen=True)
class Street:
    """One street name: what to show and the keys to match."""

    display: str  # title case, brackets and codes removed ("Main St")
    key: str  # canonical ("MAIN ST")
    core: str  # without type words ("MAIN")


def street(text: str) -> Street:
    """Keys and display form of a street name that has no units or village codes left in it."""
    words = _split_words(text)
    words = [w for w in words if w not in QUALIFIERS] or words
    toks = canonical_tokens(words)
    return Street(display=title_case(_display_street(text)), key=" ".join(toks), core=" ".join(core_tokens(toks)))


def _display_street(text: str) -> str:
    t = re.sub(r"\s+", " ", text.replace("`", "'")).strip()
    t = re.sub(r"\b(RTE|RT|ROUTE)(\d)", r"\1 \2", t, flags=re.IGNORECASE)
    t = re.sub(r"\.(?=\s|$|/)", "", t)  # "MAIN ST." -> "MAIN ST"
    t = t.replace(".", ". ").replace("  ", " ")
    return t.strip(" ,-")


def place_key(name: str) -> str:
    """Matching key of a town or village name ("Marstons Mills" and "MARSTON MILLS" -> "MARSTON MILL")."""
    words = _split_words(name)
    return " ".join(loose(t) for t in canonical_tokens(words))


# ---- numbers ---------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Number:
    """The number part of an address: `number` is the first (or only) house number, `numbers` every number it covers
    (a range gives both ends), `text` the form to show, `unit` a unit or letter that came with it."""

    number: int
    numbers: tuple[int, ...]
    text: str
    unit: str | None = None


def parse_number(text: str) -> Number | None:
    """ "52" / "150B" / "446-U1" / "14-3-B" / "1936-1942" / "14 &16" / "927 -935" -> Number; None if no number."""
    t = re.sub(r"\s+", " ", text.upper().strip().strip(",")).replace(" -", "-").replace("- ", "-")
    if not t or not t[0].isdigit():
        return None
    m = _RANGE_RX.match(t)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if a < b <= a + _RANGE_MAX_SPAN and (b - a) % 2 == 0:
            return Number(a, (a, b), f"{a}-{b}{m.group(3)}", m.group(3) or None)
    m = _NUM_RX.match(t)
    if m:
        n = int(m.group(1))
        return Number(n, (n,), f"{n}{m.group(2)}", m.group(2) or None)
    m = _NUM_UNIT_RX.match(t)
    if m:
        n = int(m.group(1))
        unit = m.group(2).strip("-")
        return Number(n, (n,), f"{n}-{unit}", unit)
    m = re.match(r"^(\d+)", t)
    if m is None:  # pragma: no cover (t starts with a digit)
        return None
    n = int(m.group(1))
    return Number(n, (n,), str(n), None)


def norm_unit(unit: str | None) -> str | None:
    """Unit for comparing: no marks, no UNIT/APT words, no leading U on a number ("U-1", "UNIT 1", "#1" -> "1")."""
    if not unit:
        return None
    u = re.sub(r"[^A-Z0-9]", "", re.sub(r"\b(UNIT|APT|STE|SUITE|NO)\b", "", unit.upper()))
    if len(u) > 1 and u[0] == "U" and u[1].isdigit():
        u = u[1:]
    return u or None


# ---- records (release builder) ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RecordAddress:
    """One assessor record's address, ready for the address table: every street name it carries (Barnstable has
    "MAIN ST./RTE 6A"), the number, the unit and the village the address itself names."""

    number: Number | None
    streets: tuple[Street, ...]
    unit: str | None
    village: str | None  # from ", VILLAGE" at the end or a village code (raw upper case), else None
    qualifier: str | None  # OFF / REAR, shown with the address

    @property
    def display(self) -> str:
        """ "52 Bridle Path", "446 Commercial St #U1", "0 Main St Rear", "1090 Main St / Rte 6A"."""
        num = self.number.text if self.number else ""
        if self.number and self.unit and self.number.unit == self.unit and "-" in num:
            num = str(self.number.number)  # "446-U1" -> "446 ... #U1"
        elif self.number and self.unit and self.number.unit == self.unit and num.endswith(self.unit):
            num, unit = num, None  # "150B": the letter is part of the number
            return " ".join(x for x in (num, " / ".join(s.display for s in self.streets), self._q()) if x)
        unit = f"#{self.unit}" if self.unit else ""
        return " ".join(x for x in (num, " / ".join(s.display for s in self.streets), self._q(), unit) if x)

    def _q(self) -> str:
        return title_case(self.qualifier) if self.qualifier else ""


def parse_record(
    site_addr: str | None,
    addr_num: str | None = None,
    full_str: str | None = None,
    location: str | None = None,
    codes: dict[str, str] | None = None,
) -> RecordAddress | None:
    """One MassGIS assessor record -> RecordAddress (None if it has no street at all).

    `codes` maps a town's trailing village codes to village names (Dennis: {"DP": "DENNIS PORT", ...}); the builder
    owns that table. FULL_STR is the street when present (SITE_ADDR minus it gives the number with its unit), else
    SITE_ADDR is split here."""
    site = re.sub(r"\s+", " ", (site_addr or "").upper()).strip()
    village: str | None = None
    if "," in site and full_str and "," not in (full_str or ""):
        site, _, tail = site.rpartition(",")
        village = tail.strip() or None
    elif "," in site and not full_str:
        head, _, tail = site.rpartition(",")
        if tail.strip() and not re.search(r"\d|\b(UNIT|LOT)\b", tail):
            site, village = head, tail.strip()
    street_txt = re.sub(r"\s+", " ", (full_str or "").upper()).strip()
    num_txt = ""
    if street_txt and street_txt in site:
        num_txt = site[: site.index(street_txt)].strip()
    elif not street_txt:
        m = re.match(r"^([0-9][0-9A-Z]*(?:\s*(?:-|&)\s*[0-9A-Z]+)*)\s+(.*)$", site)
        num_txt, street_txt = (m.group(1), m.group(2)) if m else ("", site)
    else:
        num_txt = (addr_num or "").strip()
    if not num_txt and addr_num:
        num_txt = addr_num.strip()
    number = parse_number(num_txt) if num_txt else None
    if number is None and addr_num and addr_num.strip()[:1].isdigit():
        number = parse_number(addr_num)
    if not street_txt:
        return None

    # village code at the end (Dennis "SEASIDE AVENUE DE"); "SD SD" happens
    codes = codes or {}
    words = street_txt.split()
    while len(words) > 1 and words[-1] in codes:
        village = village or codes[words[-1]]
        words.pop()
    street_txt = " ".join(words)

    # bracket hints ("(OST.)", "(W.BARN.)", "(CT & MM)") carry the village, which the address names anyway: dropped.
    # "(OFF)" and "(REAR)" are qualifiers.
    qualifier = None
    for inner in re.findall(r"\(([^)]*)\)?", street_txt):
        if inner.strip() in QUALIFIERS:
            qualifier = inner.strip()
    street_txt = re.sub(r"\([^)]*\)?", " ", street_txt)

    unit = None
    m = _UNIT_TAIL_RX.search(street_txt)
    if m and m.start() > 0:
        unit, street_txt = m.group(1) or m.group(2), street_txt[: m.start()]
    if number and number.unit and not unit:
        unit = number.unit
    loc = (location or "").strip().upper()
    if not unit and loc and not (number and len(number.numbers) > 1 and loc == str(number.numbers[-1])):
        unit = None if loc in QUALIFIERS else loc.lstrip("#").strip() or None
        if loc in QUALIFIERS:
            qualifier = qualifier or loc

    parts = [p.strip(" ,-") for p in re.split(r"/|,", street_txt)]
    words_q = [w for w in re.split(r"\s+", parts[0]) if w] if parts else []
    if len(words_q) > 1 and words_q[-1] in QUALIFIERS:
        qualifier = qualifier or words_q[-1]
    if len(words_q) > 1 and words_q[0] == "OFF":
        qualifier = qualifier or "OFF"
    streets: list[Street] = []
    for i, p in enumerate(parts):
        if not p:
            continue
        if i > 0 and p in DIRECTIONS and streets:  # Mashpee "GREAT NECK RD, NORTH"
            first = streets[-1]
            streets[-1] = street(f"{first.display} {p}")
            continue
        ws = p.split()
        while len(ws) > 1 and ws[-1] in QUALIFIERS:
            ws.pop()
        while len(ws) > 1 and ws[0] in QUALIFIERS:
            ws.pop(0)
        s = street(" ".join(ws))
        if s.key and s.key not in {x.key for x in streets}:
            streets.append(s)
    if not streets:
        return None
    return RecordAddress(number=number, streets=tuple(streets), unit=unit, village=village, qualifier=qualifier)


# ---- display ---------------------------------------------------------------------------------------------------------

_SMALL = frozenset({"OF", "THE", "AND", "AT", "BY", "ON", "IN", "TO", "FOR"})
_ROMAN = re.compile(r"^(II|III|IV|VI|VII|VIII|IX|XI|XII)$")
_KEEP_UPPER = frozenset({"US", "MA", "RR", "YMCA", "VFW", "PO", "NW", "NE", "SW", "SE", "II"})


def _title_word(w: str, first: bool) -> str:
    if not w:
        return w
    u = w.upper()
    m = _ORDINAL_RX.match(u)
    if m:
        return m.group(1) + m.group(2).lower()
    if any(c.isdigit() for c in u) or u.startswith("#"):
        return u  # "6A", "U12A", "#B1"
    if u in _KEEP_UPPER or _ROMAN.match(u):
        return u
    if u in _SMALL and not first:
        return u.lower()
    if "'" in u:
        head, *rest = u.split("'")
        out = _title_word(head, first)
        for r in rest:
            out += "'" + (r.lower() if len(r) <= 1 or (len(r) == 2 and r == "LL") else _title_word(r, False))
        return out
    if u.startswith("MC") and len(u) > 3 and u[2].isalpha():
        return "Mc" + u[2] + u[3:].lower()
    return u[0] + u[1:].lower()


def title_case(text: str) -> str:
    """Title Case that is right for addresses: "MCCARTHY" -> "McCarthy", "O'NEIL" -> "O'Neil", "PHINNEY'S" ->
    "Phinney's", "6A" stays, "1ST" -> "1st", "HEAD OF THE BAY RD" -> "Head of the Bay Rd", hyphen and slash parts each
    capitalised ("Falmouth-Sandwich Rd")."""
    t = re.sub(r"\s+", " ", text.replace("`", "'")).strip()
    parts = re.split(r"(\s+|-|/|\()", t)
    out, first = [], True
    for p in parts:
        if not p or re.fullmatch(r"\s+|-|/|\(", p):
            out.append(p)
            continue
        out.append(_title_word(p, first))
        first = False
    return "".join(out)


# ---- edit distance ---------------------------------------------------------------------------------------------------


def edit_distance(a: str, b: str, limit: int = 3) -> int:
    """Optimal string alignment distance (insert, delete, substitute, swap two neighbours), capped at limit + 1."""
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if abs(la - lb) > limit:
        return limit + 1
    prev2: list[int] = []
    prev = list(range(lb + 1))
    for i in range(1, la + 1):
        cur = [i] + [0] * lb
        best = cur[0]
        ca = a[i - 1]
        for j in range(1, lb + 1):
            cost = 0 if ca == b[j - 1] else 1
            v = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == b[j - 1]:
                v = min(v, prev2[j - 2] + 1)
            cur[j] = v
            best = min(best, v)
        if best > limit:
            return limit + 1
        prev2, prev = prev, cur
    return min(prev[lb], limit + 1)


def deletes(word: str) -> set[str]:
    """The word with one character removed, every way (SymSpell index of distance 1)."""
    return {word[:i] + word[i + 1 :] for i in range(len(word))}


# ---- queries (API) ---------------------------------------------------------------------------------------------------


@dataclass
class Query:
    """What a typed address says. `street_tokens` are canonical; `places` are place keys found at either end;
    `alt_street_tokens` is the reading without the trailing place words (both are tried: "Old Barnstable Rd" vs
    "Main St Barnstable"). `partial` = the last word may be unfinished (typeahead)."""

    text: str
    number: Number | None = None
    unit: str | None = None
    street_tokens: list[str] = field(default_factory=list)
    alt_street_tokens: list[str] | None = None
    places: list[str] = field(default_factory=list)
    zip: str | None = None
    partial: bool = True
    qualifier: str | None = None  # OFF / REAR typed with the address
    extra_readings: list[list[str]] = field(default_factory=list)  # the second name of "MAIN ST/RTE 6A"

    @property
    def readings(self) -> list[list[str]]:
        """Street readings to try, best first."""
        out = [self.street_tokens] + ([self.alt_street_tokens] if self.alt_street_tokens else [])
        return [r for r in out + self.extra_readings if r]


def _match_place(words: list[str], place_keys: dict[str, object], max_len: int = 4) -> int:
    """Length of the longest run of words at the start of `words` that names a known place (typos of one letter in
    names of 6+ letters allowed), else 0."""
    for n in range(min(max_len, len(words)), 0, -1):
        k = " ".join(loose(t) for t in canonical_tokens(words[:n]))
        if k in place_keys:
            return n
        if len(k) >= 5 and any(_near_place(k, p) for p in place_keys):
            return n
    return 0


def _near_place(k: str, p: str) -> bool:
    """One typo in one word of 5+ letters, same number of words ("HYANIS" ~ "HYANNIS"; "ST WELLFLEET" is not
    "S WELLFLEET")."""
    if abs(len(p) - len(k)) > 1:
        return False
    kw, pw = k.split(), p.split()
    if len(kw) != len(pw):
        return False
    diff = [(a, b) for a, b in zip(kw, pw, strict=True) if a != b]
    return len(diff) == 1 and min(len(diff[0][0]), len(diff[0][1])) >= 5 and edit_distance(*diff[0], 1) <= 1


def _match_place_end(words: list[str], place_keys: dict[str, object], max_len: int = 4) -> int:
    """Like _match_place, for a run of words at the end."""
    for n in range(min(max_len, len(words)), 0, -1):
        if _match_place(words[-n:], place_keys, n) == n:
            return n
    return 0


def _street_words(words: list[str]) -> list[str]:
    raw = _split_words(" ".join(words)) if words else []
    raw = [_fix_keyword(w, raw[i - 1] if i else "", raw[i + 1] if i + 1 < len(raw) else "") for i, w in enumerate(raw)]
    toks = canonical_tokens(raw)
    return [t for t in toks if t not in QUALIFIERS] or toks


def _fix_keyword(w: str, before: str, after: str) -> str:
    """One typo in ROUTE before a number ("rouet 28") or in REAR right after a street type ("rd rer")."""
    if w in SUFFIXES or w in WORDS or w in DIRECTIONS:
        return w
    if after[:1].isdigit() and 4 <= len(w) <= 6 and edit_distance(w, "ROUTE", 1) <= 1:
        return "ROUTE"
    if not after and before in SUFFIXES and 3 <= len(w) <= 5 and edit_distance(w, "REAR", 1) <= 1:
        return "REAR"
    return w


def _place_of(words: list[str], place_keys: dict[str, object]) -> str:
    k = " ".join(loose(t) for t in canonical_tokens(words))
    if k in place_keys:
        return k
    return next((p for p in place_keys if _near_place(k, p)), k)


def parse_query(text: str, place_keys: dict[str, object] | None = None) -> Query:
    """Read a typed address: number (with unit or range), street words, and places at either end, in any order, upper
    or lower case, commas or none. `place_keys` = the known town and village keys (and aliases) of the release."""
    places_known = place_keys or {}
    q = Query(text=text)
    raw = _clean(text)
    raw = re.sub(r"\([^)]*\)?", " ", raw).replace("/", " / ")  # bracket hints; "MAIN ST./RTE 6A"
    # units written with a mark: "#B1", "UNIT 3", "APT 2"
    m = re.search(r"(?:#\s*|\b(?:UNIT|APT|APARTMENT|SUITE|STE)\b\.?\s*#?\s*)([A-Z0-9][A-Z0-9&-]*)", raw)
    if m:
        q.unit = m.group(1)
        raw = (raw[: m.start()] + " " + raw[m.end() :]).strip()
    words = [w for w in re.split(r"[\s,;]+", raw) if w]
    stripped: list[str] = []  # place words taken off the end (tried again as street words)
    # ZIP, state and "Cape Cod" at the end (in any order)
    changed = True
    while words and changed:
        changed = False
        if _ZIP_RX.match(words[-1]):
            q.zip = words.pop()[:5]
            changed = True
        elif words[-1].strip(".") in STATE_WORDS and len(words) > 2:
            words.pop()
            changed = True
        elif len(words) > 2 and [w.strip(".") for w in words[-2:]] == ["CAPE", "COD"]:
            del words[-2:]
            changed = True
        elif len(words) > 1 and places_known:
            n = _match_place_end(words, places_known)
            rest = words[:-n] if n else []
            # a place only if street words are left in front of it (not just a number)
            if n and any(not w[0].isdigit() for w in rest):
                tail = words[-n:]
                q.places.insert(0, _place_of(tail, places_known))
                stripped = tail + stripped
                words = rest
                changed = True
    # places before the number ("Hyannis 77 Delta St") or before a street without one ("Yarmouth Port, Elm St")
    if words and not words[0][0].isdigit() and places_known:
        idx = next((i for i, w in enumerate(words) if w[0].isdigit()), None)
        if idx:
            n = _match_place(words[:idx], places_known)
            if n == idx:
                q.places.append(_place_of(words[:idx], places_known))
                words = words[idx:]
        elif idx is None and len(words) > 1:
            n = _match_place(words, places_known)
            if 0 < n < len(words):
                q.places.append(_place_of(words[:n], places_known))
                stripped = words[:n] + stripped
                words = words[n:]
    # number: the first word, with a unit or range glued on ("446-U1", "14-3-B", "1936-1942", "14 & 16")
    if words and words[0][0].isdigit() and not _ORDINAL_RX.match(words[0]):
        num = words.pop(0)
        if words and words[0] in ("&", "AND", "-", "TO") and len(words) > 1 and words[1].isdigit():
            num += "-" + words[1]
            del words[:2]
        elif words and re.fullmatch(r"-[A-Z0-9-]+|&\d+", words[0]):
            num += words.pop(0)
        elif words and re.fullmatch(r"[A-Z]", words[0]) and len(words) > 1 and words[1] not in SUFFIXES:
            num += words.pop(0)  # "12 A Main St" -> 12A (but "1 E St" stays E St)
        # more numbers or units glued on: "18 18A & 18B Lorena Rd", "23 A & B Edgerton Dr", "5-7 U2 Point St"
        extra = []
        while len(words) > 1 and (
            re.fullmatch(r"\d+[A-Z]?|&|U\d+[A-Z]?", words[0])
            or (re.fullmatch(r"[A-Z]", words[0]) and words[1] == "&")
            or (extra and extra[-1] == "&" and re.fullmatch(r"[A-Z]", words[0]))
        ):
            if _ORDINAL_RX.match(words[0]):
                break
            extra.append(words.pop(0))
        if extra and not q.unit:
            q.unit = "".join(extra) if extra[0][0] == "U" else None
        q.number = parse_number(num)
        if q.number and q.number.unit and not q.unit and not re.fullmatch(r"\d+[A-Z]", num):
            q.unit = q.number.unit
    # number at the end ("Main St 52") when there was none at the start
    if q.number is None and len(words) > 1 and re.fullmatch(r"\d+[A-Z]?", words[-1]) and words[-2] in SUFFIXES:
        q.number = parse_number(words.pop())
    q.qualifier = next((w for w in words if w in QUALIFIERS), None)
    if "/" in words:
        i = words.index("/")
        first, second = words[:i], [w for w in words[i + 1 :] if w != "/"]
        if first and second:
            q.extra_readings.append(_street_words(second))
            words = first
        else:
            words = first or second
    q.street_tokens = _street_words(words)
    if stripped:
        q.alt_street_tokens = _street_words(words + stripped)
    q.partial = not text.rstrip().endswith((" ", ","))
    if q.partial and words and not stripped:
        # typeahead: the last word may be the start of a name that the canonical form changed ("ST" of STEVENS)
        last = re.sub(r"[^A-Z0-9]", "", words[-1])
        if last and q.street_tokens and q.street_tokens[-1] != last:
            q.extra_readings.append([*q.street_tokens[:-1], last])
    return q
