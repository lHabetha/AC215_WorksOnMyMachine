"""wikidata_search and wikidata_sparql, with coordinates (P625) where present.

- wikidata_search: entity search (wbsearchentities on www.wikidata.org), then one SPARQL query for the P625
  coordinates of the hits. Use it to find an item ("Q1048525 golf course") or a class to query by.
- wikidata_sparql: any SELECT query on query.wikidata.org. A LIMIT (wikidata_max_rows) is added when the query
  has none. The first WKT `Point(lon lat)` value of a row becomes its lon/lat; non-Earth globes are skipped.
- wikidata_count: how many items of a class (P31, optionally with subclasses) are in an index region or a country,
  and the ones with coordinates there, with their OSM element. A country is counted by P17; a sub-national region by
  its bbox (wikibase:box) and then its own outline (states.region_of), because P131* paths time out at state level.
- wikidata_osm: the OpenStreetMap relation (P402), way (P10689) or node (P11693) of given items, with coordinates.
Wikidata data is CC0. The query service allows 5 parallel queries per client and 60 s of processing per minute;
this module runs at most 2 at a time and sends the shared User-Agent (Wikimedia's policy requires one).
"""

import asyncio
import re
import time
from typing import Any

from earthgrep.runlog import get_logger
from earthgrep_tools import states
from earthgrep_tools.cache import key_hash
from earthgrep_tools.context import ToolContext, ToolError, resolve
from earthgrep_tools.models import WikidataCount, WikidataItem, WikidataPlace, WikidataResult

log = get_logger("tools")

ENTITY = "http://www.wikidata.org/entity/"
_POINT = re.compile(r"^\s*Point\(\s*(-?[\d.eE+-]+)\s+(-?[\d.eE+-]+)\s*\)\s*$")
_LIMIT = re.compile(r"\bLIMIT\s+\d+\s*(OFFSET\s+\d+\s*)?$", re.IGNORECASE)
_QID = re.compile(r"^Q\d+$")


def parse_point(value: str) -> tuple[float, float] | None:
    """(lon, lat) of an Earth WKT point literal; None for other globes (they start with '<...entity/Q...>')."""
    m = _POINT.match(value)
    return (float(m[1]), float(m[2])) if m else None


def _items(data: dict[str, Any]) -> list[WikidataItem]:
    cols = data["head"]["vars"]
    out = []
    for b in data["results"]["bindings"]:
        values = {k: v["value"] for k, v in b.items()}
        qid = label = None
        lonlat = None
        for c in cols:
            v = b.get(c)
            if v is None:
                continue
            val = v["value"]
            if qid is None and v["type"] == "uri" and val.startswith(ENTITY) and _QID.match(val[len(ENTITY) :]):
                qid = val[len(ENTITY) :]
            if lonlat is None and v.get("datatype", "").endswith("wktLiteral"):
                lonlat = parse_point(val)
            if label is None and c.lower().endswith("label"):
                label = val
        desc = next((values[c] for c in cols if c.lower().endswith("description") and c in values), None)
        out.append(
            WikidataItem(
                qid=qid,
                label=label,
                description=desc,
                lon=lonlat[0] if lonlat else None,
                lat=lonlat[1] if lonlat else None,
                values=values,
            )
        )
    return out


async def _sparql(query: str, ctx: ToolContext) -> dict[str, Any]:
    s = ctx.settings
    key = key_hash("sparql", query)
    hit = await ctx.cache.get_json("wikidata", key)
    if hit is not None:
        return hit
    async with ctx.semaphore("wikidata", 2):
        try:
            r = await ctx.request(
                "wikidata",
                "POST",
                s.wikidata_sparql_url,
                data={"query": query},
                headers={"Accept": "application/sparql-results+json"},
                timeout_s=s.wikidata_timeout_s,
                attempts=2,  # a query that hit the 60 s server limit will hit it again
            )
        except ToolError as e:
            if e.status in (None, 500, 502, 504):
                raise ToolError(
                    "wikidata",
                    f"{e}. If the query is slow, drop transitive paths (P131*, P279*) or add a LIMIT",
                    e.status,
                ) from e
            raise
    try:
        d = r.json()
    except ValueError as e:  # the service answers some timeouts with a 200 and a Java stack trace
        raise ToolError("wikidata", f"answer is not JSON (query too slow?): {r.text[:200]}") from e
    await ctx.cache.set_json("wikidata", key, d)
    return d


async def wikidata_sparql(query: str, ctx: ToolContext | None = None) -> WikidataResult:
    """Run a SPARQL SELECT on the Wikidata Query Service. Rows beyond wikidata_max_rows are cut (truncated=True)."""
    ctx = resolve(ctx)
    n = ctx.settings.wikidata_max_rows
    q = query.strip()
    if not q:
        raise ToolError("wikidata", "empty query")
    if not _LIMIT.search(q):
        q = f"{q}\nLIMIT {n + 1}"
    d = await _sparql(q, ctx)
    items = _items(d)
    return WikidataResult(items=items[:n], columns=d["head"]["vars"], truncated=len(items) > n)


async def wikidata_search(text: str, limit: int = 10, ctx: ToolContext | None = None) -> WikidataResult:
    """Wikidata items whose label or alias matches `text` (English), best first, with P625 coordinates."""
    ctx = resolve(ctx)
    s = ctx.settings
    limit = max(1, min(int(limit), 50))
    key = key_hash("wbsearch", text.strip().lower(), limit)
    hits = await ctx.cache.get_json("wikidata", key)
    if hits is None:
        r = await ctx.request(
            "wikidata",
            "GET",
            s.wikidata_api_url,
            params={
                "action": "wbsearchentities",
                "search": text,
                "language": "en",
                "uselang": "en",
                "type": "item",
                "limit": limit,
                "format": "json",
            },
            timeout_s=30,
        )
        hits = r.json().get("search", [])
        await ctx.cache.set_json("wikidata", key, hits)
    if not hits:
        return WikidataResult(items=[], columns=["item", "itemLabel", "coord"])
    values = " ".join(f"wd:{h['id']}" for h in hits)
    d = await _sparql(
        f"SELECT ?item ?coord WHERE {{ VALUES ?item {{ {values} }} OPTIONAL {{ ?item wdt:P625 ?coord }} }}", ctx
    )
    coords: dict[str, tuple[float, float]] = {}
    for it in _items(d):
        if it.qid and it.lon is not None and it.lat is not None and it.qid not in coords:
            coords[it.qid] = (it.lon, it.lat)
    items = [
        WikidataItem(
            qid=h["id"],
            label=h.get("label") or (h.get("display", {}).get("label", {}) or {}).get("value"),
            description=h.get("description"),
            lon=coords.get(h["id"], (None, None))[0],
            lat=coords.get(h["id"], (None, None))[1],
        )
        for h in hits
    ]
    return WikidataResult(items=items, columns=["item", "itemLabel", "coord"])


# ---- counts and OSM links (v2 find_examples / set_polygon) --------------------------------------------------------

_PLACE_COLS = """(SAMPLE(?c) AS ?coord) (SAMPLE(?l) AS ?itemLabel) (SAMPLE(?r) AS ?rel) (SAMPLE(?w) AS ?way)
  (SAMPLE(?n) AS ?node)"""
_PLACE_OPTIONALS = """OPTIONAL { ?item rdfs:label ?l FILTER(LANG(?l) = "en") }
  OPTIONAL { ?item wdt:P402 ?r } OPTIONAL { ?item wdt:P10689 ?w } OPTIONAL { ?item wdt:P11693 ?n }"""


def _qid(value: str) -> str:
    q = value.strip().upper()
    if not _QID.match(q):
        raise ToolError("wikidata", f"not a Wikidata item id: {value!r} (expected like 'Q1048525')")
    return q


def _int(v: str | None) -> int | None:
    try:
        return int(v) if v else None
    except ValueError:
        return None


def _places(data: dict[str, Any]) -> list[WikidataPlace]:
    return [
        WikidataPlace(
            qid=it.qid,
            label=it.label,
            lon=it.lon,
            lat=it.lat,
            osm_relation=_int(it.values.get("rel")),
            osm_way=_int(it.values.get("way")),
            osm_node=_int(it.values.get("node")),
        )
        for it in _items(data)
        if it.qid
    ]


def _count(data: dict[str, Any]) -> int:
    rows = data["results"]["bindings"]
    return int(rows[0]["n"]["value"]) if rows and "n" in rows[0] else 0


async def country_qid(iso2: str, ctx: ToolContext | None = None) -> str:
    """The Wikidata item of a country by its ISO 3166-1 alpha-2 code (P297), skipping dissolved states (P576)."""
    ctx = resolve(ctx)
    code = iso2.strip().upper()
    if not re.fullmatch(r"[A-Z]{2}", code):
        raise ToolError("wikidata", f"not an ISO2 country code: {iso2!r}")
    d = await _sparql(
        f'SELECT ?item WHERE {{ ?item wdt:P297 "{code}" . FILTER NOT EXISTS {{ ?item wdt:P576 ?e }} }}', ctx
    )
    found = sorted((it.qid for it in _items(d) if it.qid), key=lambda q: int(q[1:]))
    if not found:
        raise ToolError("wikidata", f"no Wikidata country with ISO code {code}")
    return found[0]


async def wikidata_count(
    class_qid: str, region: str, subclasses: bool = True, ctx: ToolContext | None = None
) -> WikidataCount:
    """How many items of the class Wikidata has in `region` (an index region id such as "US-MA" or "NL", or a country
    by name or ISO2 such as "US" or "Germany"), and the places among them with coordinates in the region.

    A whole country: count = items with P17 = the country (exact, with or without coordinates). A sub-national
    region: items with coordinates in its bbox, kept when they fall inside its outline; when the bbox holds more than
    wikidata_count_max_items, count is scaled from the listed share (exact=False). Items without coordinates cannot
    be placed in a sub-national region and are not counted there."""
    ctx = resolve(ctx)
    t0 = time.monotonic()
    cls = _qid(class_qid)
    cap = ctx.settings.wikidata_count_max_items
    path = "wdt:P31/wdt:P279*" if subclasses else "wdt:P31"
    try:
        reg: states.Region | None = states.get_region(region)
    except KeyError:
        reg = None
    if reg is None or reg.id == reg.country:
        country = reg.country if reg else next((r.country for r in states.country_regions(region)), None)
        if country is None:
            raise ToolError("wikidata", f"unknown region {region!r}; use an index region id ('US-MA') or a country")
        cq = await country_qid(country, ctx)
        where = f"?item {path} wd:{cls} ; wdt:P17 wd:{cq} ."
        counted, rows = await asyncio.gather(
            _sparql(f"SELECT (COUNT(DISTINCT ?item) AS ?n) WHERE {{ {where} }}", ctx),
            _sparql(
                f"SELECT ?item {_PLACE_COLS} WHERE {{ {where} ?item wdt:P625 ?c . {_PLACE_OPTIONALS} }} "
                f"GROUP BY ?item LIMIT {cap + 1}",
                ctx,
            ),
        )
        n, listed = _count(counted), _places(rows)
        truncated = len(listed) > cap
        res = WikidataCount(
            class_qid=cls, region=reg.id if reg else country, country_qid=cq, count=n, exact=True, method="country"
        )
        places = listed[:cap]
    else:
        w, so, e, no = reg.bbox
        box = (
            f"SERVICE wikibase:box {{ ?item wdt:P625 ?c . "
            f'bd:serviceParam wikibase:cornerSouthWest "Point({w} {so})"^^geo:wktLiteral . '
            f'bd:serviceParam wikibase:cornerNorthEast "Point({e} {no})"^^geo:wktLiteral . }} '
            f"?item {path} wd:{cls} ."
        )
        counted, rows = await asyncio.gather(
            _sparql(f"SELECT (COUNT(DISTINCT ?item) AS ?n) WHERE {{ {box} }}", ctx),
            _sparql(
                f"SELECT ?item {_PLACE_COLS} WHERE {{ {box} {_PLACE_OPTIONALS} }} GROUP BY ?item LIMIT {cap + 1}", ctx
            ),
        )
        in_bbox, listed = _count(counted), _places(rows)
        truncated = len(listed) > cap
        listed = listed[:cap]
        places = [p for p in listed if p.lon is not None and states.region_of(p.lon, p.lat or 0.0) == reg.id]
        n = round(in_bbox * len(places) / len(listed)) if truncated and listed else len(places)
        res = WikidataCount(
            class_qid=cls, region=reg.id, country_qid=None, count=n, exact=not truncated, method="bbox", in_bbox=in_bbox
        )
        res.notes.append("items without coordinates cannot be placed in a sub-national region and are not counted")
        if truncated:
            res.notes.append(f"more than {cap} items in the bbox: count is scaled from the {cap} listed")
    res.places = places
    res.truncated = truncated
    res.with_osm = sum(p.osm_id is not None for p in places)
    res.ms = int((time.monotonic() - t0) * 1000)
    log.info(
        "wikidata count",
        extra={"class": cls, "region": res.region, "count": res.count, "exact": res.exact, "method": res.method,
               "places": len(places), "with_osm": res.with_osm, "ms": res.ms},
    )  # fmt: skip
    return res


async def wikidata_count_countries(
    class_qid: str, countries: list[str], subclasses: bool = True, ctx: ToolContext | None = None
) -> WikidataCount:
    """wikidata_count over several whole countries (ISO2) in one query each for the country items, the count (P17 in
    any of them, exact) and the listed places; for scopes like "the Americas and Europe" (one per-country loop would
    take minutes). region in the result is the codes joined by ",", country_qid None."""
    ctx = resolve(ctx)
    t0 = time.monotonic()
    cls = _qid(class_qid)
    codes = sorted({c.strip().upper() for c in countries})
    bad = [c for c in codes if not re.fullmatch(r"[A-Z]{2}", c)]
    if bad or not codes:
        raise ToolError("wikidata", f"not ISO2 country codes: {bad or countries!r}")
    cap = ctx.settings.wikidata_count_max_items
    path = "wdt:P31/wdt:P279*" if subclasses else "wdt:P31"
    vals = " ".join(f'"{c}"' for c in codes)
    d = await _sparql(
        f"SELECT ?item WHERE {{ VALUES ?code {{ {vals} }} ?item wdt:P297 ?code . "
        "FILTER NOT EXISTS {{ ?item wdt:P576 ?e }} }}".replace("{{", "{").replace("}}", "}"),
        ctx,
    )
    cqs = sorted({it.qid for it in _items(d) if it.qid}, key=lambda q: int(q[1:]))
    if not cqs:
        raise ToolError("wikidata", f"no Wikidata countries for {codes}")
    where = f"VALUES ?country {{ {' '.join(f'wd:{q}' for q in cqs)} }} ?item {path} wd:{cls} ; wdt:P17 ?country ."
    counted, rows = await asyncio.gather(
        _sparql(f"SELECT (COUNT(DISTINCT ?item) AS ?n) WHERE {{ {where} }}", ctx),
        _sparql(
            f"SELECT ?item {_PLACE_COLS} WHERE {{ {where} ?item wdt:P625 ?c . {_PLACE_OPTIONALS} }} "
            f"GROUP BY ?item LIMIT {cap + 1}",
            ctx,
        ),
    )
    listed = _places(rows)
    res = WikidataCount(
        class_qid=cls, region=",".join(codes), country_qid=None, count=_count(counted), exact=True, method="country",
        places=listed[:cap], truncated=len(listed) > cap,
    )  # fmt: skip
    res.with_osm = sum(p.osm_id is not None for p in res.places)
    res.ms = int((time.monotonic() - t0) * 1000)
    log.info(
        "wikidata count",
        extra={"class": cls, "region": res.region, "count": res.count, "method": "countries",
               "places": len(res.places), "ms": res.ms},
    )  # fmt: skip
    return res


async def wikidata_osm(qids: list[str], ctx: ToolContext | None = None) -> list[WikidataPlace]:
    """The OpenStreetMap element (relation P402, way P10689, node P11693), coordinates and English label of each item,
    in the order given (unknown ids come back without them). The outline itself comes from OSM (osm.py/osm_pg.py)."""
    ctx = resolve(ctx)
    ids = list(dict.fromkeys(_qid(q) for q in qids))
    found: dict[str, WikidataPlace] = {}
    for i in range(0, len(ids), 200):
        values = " ".join(f"wd:{q}" for q in ids[i : i + 200])
        d = await _sparql(
            f"SELECT ?item {_PLACE_COLS} WHERE {{ VALUES ?item {{ {values} }} OPTIONAL {{ ?item wdt:P625 ?c }} "
            f"{_PLACE_OPTIONALS} }} GROUP BY ?item",
            ctx,
        )
        found |= {p.qid: p for p in _places(d)}
    return [found.get(q) or WikidataPlace(qid=q) for q in ids]
