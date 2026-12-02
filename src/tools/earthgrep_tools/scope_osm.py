"""OSM scope resolver (v2 P24): the parts of a set_polygon scope from the OSM database (and PAD-US for US public land).

Strategies (01-final-proposal "set_polygon"; the agent picks one per part, P31 runs it):
- admin: an administrative boundary by name ("Barnstable County", "Cook County, Illinois", "Lyon"), found by jsonb
  containment on the tags GIN (boundary=administrative + name / name:en / official_name), inside the country and
  optionally inside the index regions named after a comma. Several different matches -> candidates to ask about.
- theme: a recipe per theme and country (THEMES, COUNTRY_THEMES): tag filters as in osm_find, a minimum area, unioned
  in the database. Tagging differs by country: UK national parks are IUCN V, Argentina tags protection_title, and
  the 63 US national parks are not the 420+ NPS units, so in the US national parks come from PAD-US.
- padus: PAD-US (public domain, USGS) designations and managers: NP, NF, WA, NWR, BLM, ...
- relation: one OSM relation id (from Wikidata P402 or an earlier candidate list).
Geometries come back simplified in the database (SIMPLIFY_DEG ~ 20 m) and are combined by scope_geom.

Tables: osm_polygons / osm_lines (osm2pgsql flex, infra/geo/earthgrep-osm.lua), regions (infra/aws/osm/regions.sql),
padus (P23, agent 9: columns below in PADUS_COLUMNS). Everything returns psycopg sql.Composed with literals, so the
builders are testable without a database.
"""

import json
from dataclasses import dataclass, field
from typing import Any

from earthgrep.runlog import get_logger
from earthgrep_tools.context import ToolError
from earthgrep_tools.osm import parse_conditions
from earthgrep_tools.osm_pg import conditions_sql

log = get_logger("tools.scope_osm")
SIMPLIFY_DEG = 0.0002  # ~20 m: far below a 40 m cell
MAX_CANDIDATES = 20
PADUS_TABLE = "padus"
PADUS_COLUMNS = {"name": "unit_nm", "designation": "des_tp", "manager": "mang_name", "state": "state_nm"}


@dataclass(frozen=True)
class Recipe:
    filters: list[str] = field(default_factory=list)  # osm_find tag filters, ORed
    min_area_m2: float = 0.0
    lines: bool = False  # the theme is lines (a coastline): needs a buffer
    padus: dict[str, list[str]] | None = None  # US: PAD-US designation / manager codes instead of OSM
    note: str | None = None


# Defaults for every country; COUNTRY_THEMES overrides per (country, theme).
THEMES: dict[str, Recipe] = {
    "national_parks": Recipe(["boundary=national_park", "boundary=protected_area,protect_class=2"]),
    "protected_areas": Recipe(["boundary=protected_area", "boundary=national_park", "leisure=nature_reserve"]),
    "nature_reserves": Recipe(["leisure=nature_reserve", "boundary=protected_area,protect_class=1a|1b|4"]),
    "military": Recipe(["landuse=military", "military=base|airfield|range|training_area|danger_area"]),
    "forests": Recipe(["landuse=forest", "natural=wood"], min_area_m2=5e6, note="forests of 5 km² or more"),
    "indigenous_lands": Recipe(["boundary=aboriginal_lands", "boundary=protected_area,protect_class=24"]),
    "islands": Recipe(["place=island|islet"]),
    "lakes": Recipe(["natural=water,water=lake|reservoir|lagoon"], min_area_m2=1e5, note="lakes of 0.1 km² or more"),
    "coastline": Recipe(["natural=coastline"], lines=True, note="a line: give buffer_m (e.g. 5000)"),
    "airports": Recipe(["aeroway=aerodrome"]),
    "cities": Recipe(["place=city"]),
}
_PARQUE = "boundary=protected_area,protection_title~^Parque Nacional"
COUNTRY_THEMES: dict[tuple[str, str], Recipe] = {
    ("US", "national_parks"): Recipe(padus={"designation": ["NP"]}, note="the 63 national parks (PAD-US NP)"),
    ("US", "nps_units"): Recipe(padus={"manager": ["NPS"]}, note="all National Park Service units"),
    ("US", "national_forests"): Recipe(padus={"designation": ["NF"]}),
    ("US", "wilderness"): Recipe(padus={"designation": ["WA"]}),
    ("US", "wildlife_refuges"): Recipe(padus={"designation": ["NWR"]}),
    ("US", "national_monuments"): Recipe(padus={"designation": ["NM"]}),
    ("US", "blm_land"): Recipe(padus={"manager": ["BLM"]}),
    ("US", "state_parks"): Recipe(padus={"designation": ["SP"]}),
    ("US", "military"): Recipe(["landuse=military", "military=base|airfield|range|training_area"]),
    ("GB", "national_parks"): Recipe(
        ["boundary=national_park", "boundary=protected_area,protect_class=5,protection_title~National Park"],
        note="UK national parks are IUCN class V landscapes",
    ),
    ("AR", "national_parks"): Recipe([_PARQUE, "boundary=national_park"], note="Argentina tags protection_title"),
    **{(cc, "national_parks"): Recipe([_PARQUE, "boundary=national_park"]) for cc in
       ("ES", "MX", "CO", "PE", "CL", "BO", "EC", "VE", "UY", "PY", "CR", "PA", "HN", "GT", "NI", "SV")},
    **{(cc, "national_parks"): Recipe(["boundary=national_park", "boundary=protected_area,protection_title~"
       "^Parque Nacional"]) for cc in ("BR", "PT")},
}  # fmt: skip


def recipe(theme: str, country: str | None) -> Recipe:
    """The recipe for a theme in a country (country overrides first). Unknown theme: ToolError naming the themes."""
    key = theme.strip().lower().replace(" ", "_")
    r = COUNTRY_THEMES.get(((country or "").upper(), key)) or THEMES.get(key)
    if r is None and ("US", key) in COUNTRY_THEMES:
        raise ToolError("set_polygon", f"theme {key!r} is PAD-US, US only")
    if r is None:
        known = sorted(set(THEMES) | {t for _, t in COUNTRY_THEMES})
        raise ToolError("set_polygon", f"unknown theme {theme!r}; themes: {', '.join(known)}")
    if r.padus and (country or "").upper() != "US":
        raise ToolError("set_polygon", f"theme {key!r} is PAD-US, US only")
    return r


def name_variants(name: str) -> list[str]:
    """Spellings to try as exact tag values: as given, title case, with / without a trailing 'County'."""
    n = " ".join(name.split())
    out = [n, n.title()]
    low = n.lower()
    if low.endswith(" county"):
        out.append(n[: -len(" county")])
    elif " " not in n.strip():
        out.append(f"{n.title()} County")
    return list(dict.fromkeys(out))


def _area_filter(country: str | None, regions: list[str] | None) -> Any:
    """`p.geom` touches one of the regions (ids) or one of the country's regions; nothing when neither is given."""
    from psycopg import sql

    if regions:
        cond = sql.SQL("r.id = ANY({})").format(sql.Literal(list(regions)))
    elif country:
        cond = sql.SQL("r.country = {}").format(sql.Literal(country.upper()))
    else:
        return sql.SQL("TRUE")
    return sql.SQL(
        "EXISTS (SELECT 1 FROM regions r WHERE {} AND r.geom && p.geom AND ST_Intersects(r.geom, p.geom))"
    ).format(cond)


def admin_sql(name: str, country: str | None = None, regions: list[str] | None = None) -> Any:
    """Candidates for an admin boundary name: id, name, level, area, the region of a point inside (no geometry)."""
    from psycopg import sql

    alts = [
        sql.SQL("p.tags @> {}::jsonb").format(sql.Literal(json.dumps({"boundary": "administrative", k: v})))
        for v in name_variants(name)
        for k in ("name", "name:en", "official_name")
    ]
    return sql.SQL(
        "SELECT p.osm_type, p.osm_id, p.name, p.tags ->> 'admin_level', p.area_m2, "
        "(SELECT r.id FROM regions r WHERE ST_Intersects(r.geom, ST_PointOnSurface(p.geom)) LIMIT 1) "
        "FROM osm_polygons p WHERE ({alts}) AND p.tags ->> 'admin_level' <> '2' AND {area} "
        "ORDER BY p.area_m2 DESC NULLS LAST LIMIT {n}"
    ).format(alts=sql.SQL(" OR ").join(alts), area=_area_filter(country, regions), n=sql.Literal(MAX_CANDIDATES))


def relation_sql(osm_id: int, tolerance: float = SIMPLIFY_DEG) -> Any:
    """One relation's name, tags and simplified outline (WKB)."""
    from psycopg import sql

    return sql.SQL(
        "SELECT p.name, p.tags, ST_AsBinary(ST_SimplifyPreserveTopology(p.geom, {t})) FROM osm_polygons p "
        "WHERE p.osm_type = 'R' AND p.osm_id = {i}"
    ).format(t=sql.Literal(tolerance), i=sql.Literal(int(osm_id)))


def theme_sql(r: Recipe, country: str | None, regions: list[str] | None = None, tolerance: float = SIMPLIFY_DEG) -> Any:
    """count(*) and the union (WKB) of a theme's features in a country or regions. Lines come from osm_lines.
    The tag conditions say bare `tags`: only the feature table has that column (regions has not)."""
    from psycopg import sql

    if not r.filters:
        raise ToolError("set_polygon", "this theme is a PAD-US recipe")
    where = sql.SQL(" OR ").join(sql.SQL("({})").format(conditions_sql(parse_conditions(f))) for f in r.filters)
    table = "osm_lines" if r.lines else "osm_polygons"
    size = (
        sql.SQL(" AND p.area_m2 >= {}").format(sql.Literal(r.min_area_m2))
        if r.min_area_m2 and not r.lines
        else sql.SQL("")
    )
    return sql.SQL(
        "SELECT count(*), ST_AsBinary(ST_Union(ST_SimplifyPreserveTopology(p.geom, {t}))) FROM {tab} p "
        "WHERE ({w}){size} AND {area}"
    ).format(t=sql.Literal(tolerance), tab=sql.Identifier(table), w=where, size=size,
             area=_area_filter(country, regions))  # fmt: skip


def state_codes(states: list[str]) -> list[str]:
    """PAD-US state_nm holds postal codes ("UT"): names and ids ("Utah", "US-UT") become codes; unknown ones raise."""
    from earthgrep_tools import aliases

    out = []
    for st in states:
        m = aliases.resolve(st)
        ids = [r for r in m.regions if r.startswith("US-")] if m.status == "regions" else []
        if len(ids) != 1:
            raise ToolError("set_polygon", f"not a US state: {st!r}")
        out.append(ids[0][3:])
    return out


def padus_sql(
    codes: dict[str, list[str]],
    name: str | None = None,
    states: list[str] | None = None,
    tolerance: float = SIMPLIFY_DEG,
) -> Any:
    """count(*) and union of PAD-US units by designation / manager codes, optionally a unit name and states
    (names, ids or postal codes; state_nm holds codes)."""
    from psycopg import sql

    cols = PADUS_COLUMNS
    parts = [
        sql.SQL("{} = ANY({})").format(sql.Identifier(cols[k]), sql.Literal(list(v))) for k, v in codes.items() if v
    ]
    if name:
        parts.append(sql.SQL("{} ILIKE {}").format(sql.Identifier(cols["name"]), sql.Literal(f"%{name}%")))
    if states:
        codes_ = state_codes(states)
        parts.append(sql.SQL("{} = ANY({})").format(sql.Identifier(cols["state"]), sql.Literal(codes_)))
    if not parts:
        raise ToolError("set_polygon", "padus needs a designation, a manager or a unit name")
    return sql.SQL(
        "SELECT count(*), ST_AsBinary(ST_Union(ST_SimplifyPreserveTopology(geom, {t}))) FROM {tab} WHERE {w}"
    ).format(t=sql.Literal(tolerance), tab=sql.Identifier(PADUS_TABLE), w=sql.SQL(" AND ").join(parts))


@dataclass
class AdminCandidate:
    osm_id: int
    name: str | None
    admin_level: str | None
    area_km2: float | None
    region: str | None

    def label(self) -> str:
        bits = [self.region or "outside the index", f"admin level {self.admin_level}" if self.admin_level else ""]
        return f"{self.name} ({', '.join(b for b in bits if b)}, osm_relation {self.osm_id})"


def pick_admin(cands: list[AdminCandidate], query: str = "") -> AdminCandidate | list[AdminCandidate] | None:
    """One clear match, a list to ask about, or None. Same name in the same region at different levels (a city and
    its county of one name) still asks; one candidate per region and level counts once. The query's own name (before
    the first comma) settles it when exactly one candidate has that full name and every other name is part of it:
    "X County, State" means the county, not the city X; "X, State" still asks."""
    seen: dict[tuple[str | None, str | None], AdminCandidate] = {}
    for c in cands:
        seen.setdefault((c.region, c.admin_level), c)
    uniq = list(seen.values())
    if not uniq:
        return None
    if len(uniq) == 1:
        return uniq[0]
    said = query.split(",", 1)[0].strip().casefold()
    exact = [c for c in uniq if (c.name or "").casefold() == said]
    if said and len(exact) == 1:
        rest = [(c.name or "").casefold() for c in uniq if c is not exact[0]]
        if all(n and n != said and n in said for n in rest):
            return exact[0]
    return uniq


@dataclass
class PartGeom:
    """One part as found: its geometry (shapely, WGS84; None when nothing matched) and what to tell the agent."""

    found: int
    geometry: Any = None
    note: str | None = None
    candidates: list[str] = field(default_factory=list)  # ambiguous admin names


async def _one(conn: Any, query: Any) -> tuple[Any, ...] | None:
    cur = await conn.execute(query)
    return await cur.fetchone()


def _geom(wkb: Any) -> Any:
    import shapely

    return shapely.from_wkb(bytes(wkb)) if wkb is not None else None


async def fetch_admin(conn: Any, query: str, country: str | None, regions: list[str] | None = None) -> PartGeom:
    """An admin boundary by name; candidates when the name means several places."""
    cur = await conn.execute(admin_sql(query, country, regions))
    rows = await cur.fetchall()
    cands = [
        AdminCandidate(int(i), n, lvl, round(a / 1e6, 1) if a is not None else None, reg)
        for t, i, n, lvl, a, reg in rows
        if t == "R"
    ]
    # admin_sql keeps every boundary that touches the named regions, so a county on the state line ("Escambia
    # County, Florida" also finds Escambia County, Alabama) came back as a second candidate and the agent asked the
    # user. A candidate whose inside lies in the named regions wins; only when none does are all of them kept.
    inside = [c for c in cands if regions and c.region in regions]
    got = pick_admin(inside or cands, query)
    log.info("admin lookup", extra={"query": query, "country": country, "candidates": len(cands)})
    if got is None:
        return PartGeom(0, note=f"no admin boundary named {query!r}")
    if isinstance(got, list):
        return PartGeom(len(got), candidates=[c.label() for c in got], note="several places have this name")
    part = await fetch_relation(conn, got.osm_id)
    part.note = got.label()
    return part


async def fetch_relation(conn: Any, osm_id: int) -> PartGeom:
    row = await _one(conn, relation_sql(osm_id))
    if row is None:
        return PartGeom(0, note=f"OSM relation {osm_id} is not an area in our OSM database")
    return PartGeom(1, _geom(row[2]), note=row[0])


async def fetch_theme(conn: Any, theme: str, country: str | None, regions: list[str] | None = None) -> PartGeom:
    r = recipe(theme, country)
    if r.padus:
        return await fetch_padus(conn, r.padus, note=r.note)
    row = await _one(conn, theme_sql(r, country, regions))
    n = int(row[0]) if row else 0
    log.info("theme", extra={"theme": theme, "country": country, "regions": regions, "found": n})
    return PartGeom(n, _geom(row[1]) if row and n else None, note=r.note)


async def fetch_padus(
    conn: Any, codes: dict[str, list[str]], name: str | None = None, states: list[str] | None = None,
    note: str | None = None,
) -> PartGeom:  # fmt: skip
    row = await _one(conn, padus_sql(codes, name, states))
    n = int(row[0]) if row else 0
    return PartGeom(n, _geom(row[1]) if row and n else None, note=note)
