"""Region alias table (v2 P22): region words -> index regions, named groups, cell estimates.

set_scope's first strategy: countries, states and the other index regions (581 in 49 countries), the contiguous US,
"everywhere" and named groups such as "New England" resolve here in well under 50 ms, with no polygon. Anything else
(a county, a city, national parks) is `unknown`: set_scope answers needs_polygon and the agent calls set_polygon.

- Names come from data/region_aliases.json (built by aliases_build.py from Wikidata, CC0): every region's own name,
  its Wikidata labels in English and the country's languages, ISO 3166-2 style ids ("US-MA", "DE-BY"), bare US state
  codes ("MA"), and ISO2/ISO3 country codes where no US state has the same code ("DE" is Delaware, as in states.py).
- A country of the world outside our 49 ("Kenya") or another continent resolves to `outside`.
- Several different matches ("Georgia": the US state or the country; "Córdoba": Argentina or Colombia) resolve to
  `ambiguous` with the options, so the agent asks. A country beats its own subdivisions of the same name ("Mexico").
- Cell estimates: the region's land area (geodesic, from the shoreline-clipped outlines) / the cell's area. Checked
  against the 2025 l320 build: Rhode Island 27,856 estimated vs 27,872 cells, Netherlands 405,730 vs 405,622.
"""

import json
import re
import unicodedata
from functools import cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from earthgrep.runlog import get_logger
from earthgrep_tools.states import COUNTRY_NAMES, NOT_CONUS

log = get_logger("tools.aliases")

DATA = Path(__file__).parent / "data" / "region_aliases.json"
ALL = "ALL"  # the search service's id for every region
OTHER_CONTINENTS = ("africa", "asia", "oceania", "antarctica", "middle east", "australia and oceania")
EUROPE = ["AT", "BE", "CH", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GB", "HU", "IE", "IS", "IT", "LT", "LU", "LV",
          "NL", "NO", "PL", "PT", "SE", "SI", "SK", "UA"]  # fmt: skip
CENTRAL_AMERICA = ["BZ", "CR", "GT", "HN", "NI", "PA", "SV"]
SOUTH_AMERICA = ["AR", "BO", "BR", "CL", "CO", "EC", "GF", "GY", "PE", "PY", "SR", "UY", "VE"]
CONUS = "conus"  # marker member: the 48 contiguous states + DC


def _us(codes: str) -> list[str]:
    return [f"US-{c}" for c in codes.split()]


class Group(BaseModel):
    name: str
    aliases: list[str] = Field(default_factory=list)
    members: list[str]  # region ids or country codes
    missing: list[str] = Field(default_factory=list)  # parts outside our coverage, named to the user
    note: str | None = None  # how the group is defined, when people disagree


# Named groups. US ones follow the Census regions and divisions where those exist.
# fmt: off
GROUPS: list[Group] = [
    Group(name="Everywhere", aliases=["all", "anywhere", "the world", "world", "worldwide", "globally", "earth",
          "all countries", "all 49 countries"], members=[ALL], missing=["Africa", "Asia", "Oceania", "the Balkans, "
          "Romania, Greece and some other European countries"], note="our index covers 49 countries in the Americas "
          "and Europe"),
    Group(name="Contiguous US", aliases=["conus", "lower 48", "the lower 48", "contiguous united states",
          "continental us", "continental united states", "mainland us", "lower 48 states"],
          members=[CONUS]),
    Group(name="New England", members=_us("CT ME MA NH RI VT")),
    Group(name="Mid-Atlantic", aliases=["middle atlantic"], members=_us("NJ NY PA"), note="Census division"),
    Group(name="Northeast US", aliases=["northeast", "the northeast", "northeastern us"],
          members=_us("CT ME MA NH RI VT NJ NY PA"), note="Census region"),
    Group(name="Midwest", aliases=["the midwest", "midwestern us"],
          members=_us("IL IN MI OH WI IA KS MN MO NE ND SD"), note="Census region"),
    Group(name="Southern US", aliases=["the south", "american south", "southern states"],
          members=_us("DE DC FL GA MD NC SC VA WV AL KY MS TN AR LA OK TX"), note="Census region"),
    Group(name="Western US", aliases=["the west", "american west", "western states"],
          members=_us("AZ CO ID MT NV NM UT WY AK CA HI OR WA"), note="Census region"),
    Group(name="Deep South", members=_us("AL GA LA MS SC")),
    Group(name="Southeast US", aliases=["southeast", "the southeast", "south atlantic states"],
          members=_us("DE DC FL GA MD NC SC VA WV"), note="Census South Atlantic division"),
    Group(name="Mountain West", aliases=["mountain states", "rocky mountain states"],
          members=_us("AZ CO ID MT NV NM UT WY"), note="Census Mountain division"),
    Group(name="Pacific Northwest", aliases=["pnw"], members=_us("WA OR ID")),
    Group(name="West Coast", aliases=["us west coast", "pacific coast states"], members=_us("CA OR WA")),
    Group(name="East Coast", aliases=["us east coast", "atlantic coast states", "eastern seaboard"],
          members=_us("ME NH MA RI CT NY NJ DE MD DC VA NC SC GA FL"), note="states on the Atlantic, plus DC"),
    Group(name="Gulf Coast", aliases=["gulf states", "gulf coast states"], members=_us("TX LA MS AL FL")),
    Group(name="Great Lakes states", aliases=["great lakes region", "great lakes"],
          members=_us("IL IN MI MN NY OH PA WI")),
    Group(name="Four Corners states", aliases=["four corners"], members=_us("AZ CO NM UT")),
    Group(name="Maritimes", aliases=["maritime provinces"], members=["CA-NB", "CA-NS", "CA-PE"]),
    Group(name="Atlantic Canada", members=["CA-NB", "CA-NS", "CA-PE", "CA-NL"]),
    Group(name="Canadian Prairies", aliases=["prairie provinces", "the prairies"], members=["CA-AB", "CA-SK", "CA-MB"]),
    Group(name="North America", members=["US", "CA", "MX"], missing=["Greenland", "the Caribbean"]),
    Group(name="Central America", members=CENTRAL_AMERICA),
    Group(name="South America", members=SOUTH_AMERICA),
    Group(name="Latin America", members=["MX", *CENTRAL_AMERICA, *SOUTH_AMERICA], missing=["the Caribbean"]),
    Group(name="The Americas", aliases=["americas"], members=["US", "CA", "MX", *CENTRAL_AMERICA, *SOUTH_AMERICA],
          missing=["Greenland", "the Caribbean"]),
    Group(name="Andean countries", aliases=["andean community", "andes countries"], members=["BO", "CO", "EC", "PE"]),
    Group(name="Southern Cone", members=["AR", "CL", "UY"]),
    Group(name="The Guianas", aliases=["guianas"], members=["GY", "SR", "GF"]),
    Group(name="Europe", aliases=["european countries"], members=EUROPE,
          missing=["Romania", "Greece", "Croatia", "Bulgaria", "the western Balkans", "Belarus", "Moldova", "Malta",
                   "Cyprus"]),
    Group(name="Benelux", members=["BE", "NL", "LU"]),
    Group(name="Scandinavia", members=["DK", "NO", "SE"]),
    Group(name="Nordic countries", aliases=["nordics", "the nordics"], members=["DK", "FI", "IS", "NO", "SE"]),
    Group(name="DACH", aliases=["german-speaking countries"], members=["DE", "AT", "CH"]),
    Group(name="Iberian Peninsula", aliases=["iberia"], members=["ES", "PT"], missing=["Andorra"]),
    Group(name="British Isles", members=["GB", "IE"]),
    Group(name="Great Britain", members=["GB-ENG", "GB-SCT", "GB-WLS"]),
    Group(name="Visegrad countries", aliases=["visegrad group", "v4"], members=["CZ", "HU", "PL", "SK"]),
    Group(name="Baltic states", aliases=["baltics", "the baltics", "baltic countries"], members=["EE", "LV", "LT"]),
]
# fmt: on
# Names that mean more than one region where only the user knows which (code finds the rest itself).
EXTRA_OPTIONS = {"new york": "New York City (a polygon)", "washington": "Washington, D.C. (US-DC)"}
PREFER = {"florida": "US-FL"}  # a name shared by regions where one is meant almost always


def fold(s: str) -> str:
    """Lower case ASCII words: "Île-de-France" -> "ile de france"."""
    s = unicodedata.normalize("NFKD", s.strip()).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


class Option(BaseModel):
    label: str
    regions: list[str] = Field(default_factory=list)  # empty: outside coverage or needs a polygon
    outside: bool = False


class RegionMatch(BaseModel):
    """What one region term means. regions are compact search service ids: a country code when the whole country is
    meant ("US", "DE"), ALL for everywhere, else region ids ("US-MA")."""

    term: str
    status: Literal["regions", "ambiguous", "outside", "unknown"]
    label: str = ""  # for the scope line: "New England", "Massachusetts"
    regions: list[str] = Field(default_factory=list)
    options: list[Option] = Field(default_factory=list)  # ambiguous: what to ask the user
    missing: list[str] = Field(default_factory=list)  # named parts outside our coverage
    note: str | None = None


class _Region(BaseModel):
    id: str
    name: str  # as in the index ("Bayern")
    label: str  # English ("Bavaria")
    country: str
    wikidata: str | None
    names: list[str]
    area_km2: float
    cells: dict[str, int]


@cache
def _data() -> tuple[dict[str, _Region], dict[str, dict]]:
    d = json.loads(DATA.read_text())
    return {r["id"]: _Region(**r) for r in d["regions"]}, d["countries"]


def region_ids(country: str | None = None) -> list[str]:
    rs = _data()[0]
    return sorted(r for r, v in rs.items() if country is None or v.country == country)


def conus_ids() -> list[str]:
    return [r for r in region_ids("US") if r not in NOT_CONUS]


def region_name(rid: str) -> str:
    """English name: a country's ("Germany") or the region's ("Bavaria")."""
    if rid == ALL:
        return "all 49 countries"
    return COUNTRY_NAMES.get(rid) or _data()[0][rid].label


def expand(ids: list[str]) -> list[str]:
    """Compact ids (ALL, country codes, region ids, the CONUS marker) -> sorted region ids."""
    out: set[str] = set()
    for i in ids:
        if i == ALL:
            out.update(region_ids())
        elif i == CONUS:
            out.update(conus_ids())
        elif i in COUNTRY_NAMES and i not in _data()[0]:
            out.update(region_ids(i))
        elif i in _data()[0]:
            out.add(i)
        else:
            raise KeyError(f"unknown region id {i!r}")
    return sorted(out)


def compact(ids: list[str]) -> list[str]:
    """The fewest search service ids for a set of regions: whole countries as their code, everything as ALL."""
    have = set(expand(ids))
    if have == set(region_ids()):
        return [ALL]
    out = []
    for cc in sorted(COUNTRY_NAMES):
        mine = set(region_ids(cc))
        out += [cc] if mine <= have else sorted(mine & have)
    return out


def area_km2(ids: list[str]) -> float:
    rs = _data()[0]
    return round(sum(rs[r].area_km2 for r in expand(ids)), 1)


def cell_estimate(ids: list[str], resolution_m: int) -> int:
    """Cells at 40 or 320 m in the regions (land area / cell area; within ~1 % of the l320 build where measured)."""
    rs = _data()[0]
    return sum(rs[r].cells[str(int(resolution_m))] for r in expand(ids))


Target = tuple[str, str]  # (kind, key): ("region", "US-MA"), ("country", "DE"), ("group", "New England"),
# ("outside", "GE"), ("continent", "africa"), ("extra", "new york")


@cache
def _index() -> tuple[dict[str, set[Target]], dict[str, set[Target]]]:
    """Two name indexes: primary (own names, codes, group names) and alias (Wikidata labels and alt labels)."""
    rs, countries = _data()
    primary: dict[str, set[Target]] = {}
    alias: dict[str, set[Target]] = {}

    def add(ix: dict[str, set[Target]], name: str, t: Target, short_ok: bool = False) -> None:
        k = fold(name)
        if k and (short_ok or len(k) > 3):
            ix.setdefault(k, set()).add(t)

    us_codes = {r[3:] for r in region_ids("US")}
    for r in rs.values():
        t: Target = ("country", r.id) if r.id in COUNTRY_NAMES else ("region", r.id)
        if r.id not in us_codes:  # "PA" is Pennsylvania, not Panama
            add(primary, r.id, t, short_ok=True)
        add(primary, r.name, t, short_ok=True)
        add(primary, r.label, t, short_ok=True)
        if r.country == "US" and r.id != "US":
            add(primary, r.id[3:], t, short_ok=True)
        for n in r.names:
            add(alias, n, t)
    for iso, c in countries.items():
        t = ("country", iso) if iso in COUNTRY_NAMES else ("outside", iso)
        if iso not in us_codes:
            add(primary, iso, t, short_ok=True)
        if c.get("iso3"):
            add(primary, c["iso3"], t, short_ok=True)
        for n in c["names"]:
            add(primary if t[0] == "outside" or n == COUNTRY_NAMES.get(iso) else alias, n, t)
    for n in ("USA", "U.S.", "U.S.A.", "United States of America", "America"):
        add(primary, n, ("country", "US"), short_ok=True)
    for n in ("UK", "U.K.", "Britain"):
        add(primary, n, ("country", "GB"), short_ok=True)
    for g in GROUPS:
        for n in [g.name, *g.aliases]:
            add(primary, n, ("group", g.name), short_ok=True)
    for n in OTHER_CONTINENTS:
        add(primary, n, ("continent", n))
    for n in EXTRA_OPTIONS:
        add(primary, n, ("extra", n))
    return primary, alias


def _label(t: Target) -> str:
    kind, key = t
    if kind in ("region", "country"):
        name = region_name(key)
        cc = _data()[0][key].country if kind == "region" else key
        return name if kind == "country" else f"{name} ({COUNTRY_NAMES[cc]})"
    if kind == "outside":
        return _data()[1][key]["label"] or key
    return EXTRA_OPTIONS.get(key, key.title())


def _option(t: Target) -> Option:
    kind, key = t
    if kind in ("region", "country"):
        return Option(label=_label(t), regions=[key])
    if kind == "outside":
        return Option(label=f"{_label(t)}, the country (outside our coverage)", outside=True)
    if kind == "group":
        return Option(label=key, regions=compact(next(g for g in GROUPS if g.name == key).members))
    return Option(label=_label(t), outside=kind in ("outside", "continent"))


def resolve(term: str) -> RegionMatch:
    """One region term ("Massachusetts", "MA", "New England", "Bavaria", "Georgia") -> regions or why not."""
    m = _resolve(term)
    log.info("region term", extra={"term": term, "status": m.status, "regions": m.regions[:10],
                                   "options": len(m.options)})  # fmt: skip
    return m


def _resolve(term: str) -> RegionMatch:
    q = re.sub(r"^(the |in |state of |province of )", "", fold(term))
    primary, alias = _index()
    hits = primary.get(q) or alias.get(q) or set()
    if q in PREFER:
        hits = {("region", PREFER[q])}
    # a country beats its own regions of the same name ("Mexico"); "extra" adds the meaning code cannot see
    countries = {k for kind, k in hits if kind == "country"}
    hits = {t for t in hits if not (t[0] == "region" and _data()[0][t[1]].country in countries)}
    if q in EXTRA_OPTIONS:
        hits |= {t for t in primary.get(q, set()) | alias.get(q, set()) if t[0] == "region"}
    if not hits:
        return RegionMatch(term=term, status="unknown")
    if len(hits) > 1:
        return RegionMatch(term=term, status="ambiguous", options=[_option(t) for t in sorted(hits)])
    (kind, key) = t = next(iter(hits))
    if kind in ("outside", "continent"):
        return RegionMatch(term=term, status="outside", label=_label(t), missing=[_label(t)])
    if kind == "group":
        g = next(g for g in GROUPS if g.name == key)
        return RegionMatch(term=term, status="regions", label=g.name, regions=compact(g.members), missing=g.missing,
                           note=g.note)  # fmt: skip
    return RegionMatch(term=term, status="regions", label=region_name(key), regions=[key])


def resolve_all(terms: list[str]) -> list[RegionMatch]:
    return [resolve(t) for t in terms]
