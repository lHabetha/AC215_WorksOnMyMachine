"""osm_find: OSM places by tag, via the Overpass API (default) or the Geo VM's PostGIS database (osm_pg.py).

Backend: EARTHGREP_OSM_BACKEND=overpass|postgis (default overpass); postgis reads EARTHGREP_OSM_DSN and falls back to
Overpass when the database cannot be reached (the result's `fallback` and summary() say so). Both backends share the
tag-filter syntax (parse_conditions), the area rules (resolve_area), the seeded sampling (_sample) and the outline
simplification (simplify_to), and return the same OsmFindResult.

One query per area: `out count; out geom qt GEOM_CAP;` = the number of matches plus tags and outlines of the first
GEOM_CAP. On 20 Oct 2026 the area scan dominated (MA golf courses: 20 s for centres only, 21 s with all 360
outlines, 4 MB), so asking for outlines costs no extra round trip. Only when more than GEOM_CAP match does it fall
back to the two-step route of experiments/first-osm-tests/osm.py: centres + tags of everything (`out tags center`),
sample, then outlines of the sampled ways/relations (`out geom`). Polygons are preferred over points when sampling;
nodes come back as kind="point" without an outline.

Areas: a state region is queried by its bbox and filtered to the state outline locally (the same outlines as the
index shards); `region=None, bbox=None` means all of CONUS, which one Overpass query cannot answer in time (the
golf courses of CONUS did not finish in 180 s on 20 Oct 2026), so it is split into 5-degree boxes that touch a
state, shuffled (seeded by the query), and at most overpass_max_chunks of them are scanned; `complete` is False
then. Servers: the primary is raced against the next mirror after overpass_hedge_s without an answer, and errors
(429, 504, timeouts, Overpass "runtime error" remarks) move on to the next mirror.
"""

import asyncio
import math
import random
import re
import time
from typing import Any
from urllib.parse import urlparse

from earthgrep_tools import states as rg
from earthgrep_tools.cache import key_hash
from earthgrep_tools.context import ToolContext, ToolError, resolve
from earthgrep_tools.models import BBox, OsmFindResult, Place

MAX_VERTICES = 200
MAX_LIMIT = 500
CHUNK_DEG = 5.0
CHUNK_ABOVE_DEG2 = 150.0  # bboxes larger than this are split (every state but Alaska is smaller)
GEOM_CAP = 1500  # elements with outlines in the one-query route
_KEY = re.compile(r"^[A-Za-z0-9_:.\-]+$")
_COND = re.compile(r"^\s*(?P<k>[^=!~]+?)\s*(?:(?P<op>!=|=|~|!~)\s*(?P<v>.*?))?\s*$")


Cond = tuple[str, str | None, str | None]  # (key, op, value); op None = the key exists


def parse_conditions(text: str) -> list[Cond]:
    """One tag filter in a friendly syntax -> its conditions, all of which must hold (joined by ','):

    'leisure=golf_course' -> [("leisure", "=", "golf_course")];  'leisure' or 'leisure=*' -> [("leisure", None, None)];
    'sport=golf|tennis' (any of the values), 'name~Airport' (regex), 'k!=v', 'k!~re'.
    """
    out: list[Cond] = []
    for cond in text.split(","):
        m = _COND.match(cond)
        if not m or not cond.strip():
            raise ValueError(f"bad tag filter {text!r}")
        k, op, v = m["k"], m["op"], m["v"]
        if not _KEY.match(k):
            raise ValueError(f"bad tag key {k!r} in {text!r}")
        if op is None or (op == "=" and v == "*"):
            out.append((k, None, None))
            continue
        if not v:
            raise ValueError(f"empty value in {text!r}")
        out.append((k, op, v))
    return out


def parse_filter(text: str) -> str:
    """One tag filter (parse_conditions syntax) -> Overpass QL brackets:

    'leisure=golf_course' -> ["leisure"="golf_course"];  'leisure' or 'leisure=*' -> ["leisure"];
    'sport=golf|tennis' -> ["sport"~"^(golf|tennis)$"];  'name~Airport' -> ["name"~"Airport"];
    'k!=v', 'k!~re';  'power=plant,plant:source=solar' -> ["power"="plant"]["plant:source"="solar"].
    """
    out = []
    for k, op, v in parse_conditions(text):
        if op is None or v is None:
            out.append(f'["{k}"]')
            continue
        v = v.replace("\\", "\\\\").replace('"', '\\"')
        if op == "=" and "|" in v:
            out.append(f'["{k}"~"^({v})$"]')
        else:
            out.append(f'["{k}"{op}"{v}"]')
    return "".join(out)


def _area_query(filters: list[str], bbox: BBox, timeout_s: int, geom_cap: int | None = GEOM_CAP) -> str:
    """geom_cap: `out count` + outlines of the first geom_cap matches; None: centres + tags of all matches."""
    w, s, e, n = bbox
    b = f"({s:.5f},{w:.5f},{n:.5f},{e:.5f})"
    body = "".join(f"nwr{f}{b};" for f in filters)
    out = f"out count;out geom qt {geom_cap};" if geom_cap else "out tags center qt;"
    return f"[out:json][timeout:{timeout_s}];({body});{out}"


def _count(d: dict[str, Any]) -> int | None:
    for el in d.get("elements", []):
        if el.get("type") == "count":
            return int(el.get("tags", {}).get("total", 0))
    return None


def _geom_query(ids: dict[str, list[int]], timeout_s: int) -> str:
    body = "".join(f"{t}(id:{','.join(map(str, sorted(v)))});" for t, v in ids.items() if v)
    return f"[out:json][timeout:{timeout_s}];({body});out geom qt;"


def _chunks(bbox: BBox, keep: set[str] | None) -> list[BBox]:
    """5-degree boxes covering bbox, only those touching a region in `keep` (all regions when None)."""
    from shapely.geometry import box, shape

    shapes = [shape(f["geometry"]) for f in rg._load()[1]["features"] if keep is None or f["properties"]["id"] in keep]
    w, s, e, n = bbox
    out = []
    for i in range(math.ceil((e - w) / CHUNK_DEG)):
        for j in range(math.ceil((n - s) / CHUNK_DEG)):
            c = (w + i * CHUNK_DEG, s + j * CHUNK_DEG, min(e, w + (i + 1) * CHUNK_DEG), min(n, s + (j + 1) * CHUNK_DEG))
            if any(g.intersects(box(*c)) for g in shapes):
                out.append(c)
    return out


async def overpass(query: str, ctx: ToolContext | None = None) -> tuple[dict[str, Any], str | None]:
    """POST one Overpass QL query (cached 24 h). Returns (json, endpoint url, None if from cache)."""
    ctx = resolve(ctx)
    s = ctx.settings
    key = key_hash("overpass", query)
    hit = await ctx.cache.get_json("overpass", key)
    if hit is not None:
        return hit, None
    urls = list(s.overpass_urls)
    budget = max(len(urls), s.max_attempts)
    launched = 0
    errors: list[str] = []
    tasks: dict[asyncio.Task, str] = {}

    async def post(url: str) -> dict[str, Any]:
        async with ctx.semaphore("overpass", 2):  # Overpass gives each IP two slots
            r = await ctx.request(
                "overpass",
                "POST",
                url,
                data={"data": query},
                timeout_s=s.overpass_timeout_s,
                min_interval_s=s.overpass_min_interval_s,
                attempts=1,
            )
        try:
            d = r.json()
        except ValueError as e:
            raise ToolError("overpass", f"{url}: answer is not JSON ({e})") from e
        remark = d.get("remark") or ""
        if "runtime error" in remark:  # e.g. 'runtime error: Query timed out in "query" at line 1 after 91 seconds.'
            raise ToolError("overpass", f"{urlparse(url).netloc}: {remark[:200]}")
        return d

    async def launch() -> None:
        nonlocal launched
        if launched >= len(urls):  # every server failed once: back off before the next round
            await ctx.sleep(s.backoff_s * 2 ** (launched - len(urls)))
        url = urls[launched % len(urls)]
        launched += 1
        tasks[asyncio.create_task(post(url))] = url

    await launch()
    try:
        while tasks:
            hedge = s.overpass_hedge_s if launched < budget and len(tasks) == 1 else None
            done, _ = await asyncio.wait(tasks, timeout=hedge, return_when=asyncio.FIRST_COMPLETED)
            if not done:
                await launch()  # no answer yet: race the next mirror
                continue
            for t in done:
                url = tasks.pop(t)
                exc = t.exception()
                if exc is None:
                    d = t.result()
                    await ctx.cache.set_json("overpass", key, d)
                    return d, url
                if (
                    isinstance(exc, ToolError)
                    and exc.status is not None
                    and exc.status not in (429, 500, 502, 503, 504)
                ):
                    raise ToolError("overpass", f"query rejected ({exc}); check the tag filters", exc.status)
                errors.append(f"{urlparse(url).netloc}: {exc}"[:240])
            if not tasks and launched < budget:
                await launch()
    finally:
        for t in tasks:  # the loser of a hedge race, or everything when the caller gives up
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    raise ToolError("overpass", "all servers failed: " + " | ".join(errors))


def _outline(el: dict[str, Any]) -> Any:
    """Shapely polygon from an `out geom` way or multipolygon relation; None for open ways / unusable relations."""
    from shapely.geometry import LineString, Polygon
    from shapely.ops import polygonize, unary_union

    if el["type"] == "way":
        pts = [(p["lon"], p["lat"]) for p in el.get("geometry") or [] if p]
        if len(pts) >= 4 and pts[0] == pts[-1]:
            g = Polygon(pts)
            return g if g.is_valid else g.buffer(0)
        return None
    if el["type"] == "relation":
        rings: dict[str, list] = {"outer": [], "inner": []}
        for m in el.get("members", []):
            if m.get("type") == "way" and m.get("geometry"):
                pts = [(p["lon"], p["lat"]) for p in m["geometry"] if p]
                if len(pts) >= 2:
                    rings["inner" if m.get("role") == "inner" else "outer"].append(LineString(pts))
        outer = list(polygonize(unary_union(rings["outer"]))) if rings["outer"] else []
        if not outer:
            return None
        g = unary_union(outer)
        if rings["inner"]:
            inner = list(polygonize(unary_union(rings["inner"])))
            if inner:
                g = g.difference(unary_union(inner))
        return g if not g.is_empty else None
    return None


def simplify_to(geom: Any, max_vertices: int = MAX_VERTICES) -> Any:
    """Simplify until the outline has at most max_vertices coordinates; drops the smallest parts of a
    multipolygon if simplifying alone cannot get there."""
    import shapely
    from shapely.geometry import MultiPolygon

    if shapely.get_num_coordinates(geom) <= max_vertices:
        return geom
    tol = 1e-5
    g = geom
    while tol < 0.05:
        g = geom.simplify(tol, preserve_topology=True)
        if shapely.get_num_coordinates(g) <= max_vertices:
            return g
        tol *= 2
    if isinstance(g, MultiPolygon):
        parts, used = [], 0
        for p in sorted(g.geoms, key=lambda p: p.area, reverse=True):
            n = shapely.get_num_coordinates(p)
            if used + n <= max_vertices:
                parts.append(p)
                used += n
        if parts:
            return MultiPolygon(parts) if len(parts) > 1 else parts[0]
    return geom.envelope  # last resort: 5 vertices


def geodesic_area_m2(geom: Any) -> float:
    from pyproj import Geod

    return abs(Geod(ellps="WGS84").geometry_area_perimeter(geom)[0])


def _centre(el: dict[str, Any]) -> tuple[float, float] | None:
    """`out center` centre, else the centre of `out geom` bounds (the same bbox centre Overpass computes)."""
    if b := el.get("bounds"):
        return ((b["minlon"] + b["maxlon"]) / 2, (b["minlat"] + b["maxlat"]) / 2)
    c = el.get("center") or el
    return (c["lon"], c["lat"]) if "lat" in c and "lon" in c else None


def _sample(cands: list[dict[str, Any]], limit: int, seed: str) -> list[dict[str, Any]]:
    """Random sample of `limit` (seeded, so the same query returns the same places), ways/relations first."""
    if len(cands) <= limit:
        return cands
    rnd = random.Random(seed)
    areas = [c for c in cands if c["type"] != "node"]
    nodes = [c for c in cands if c["type"] == "node"]
    if len(areas) >= limit:
        return rnd.sample(areas, limit)
    return areas + rnd.sample(nodes, limit - len(areas))


def check_tags(tags: list[str]) -> list[str]:
    """The tag filters as Overpass QL (also the `filters` of every result); ToolError on bad input."""
    if not tags:
        raise ToolError("osm_find", "give at least one tag filter, e.g. 'leisure=golf_course'")
    try:
        return [parse_filter(t) for t in tags]
    except ValueError as e:
        raise ToolError("osm_find", str(e)) from e


def resolve_area(region: str | None, bbox: list[float] | None, notes: list[str]) -> tuple[str, set[str] | None, BBox]:
    """(area label, region ids a place's centre must lie in or None for a plain bbox, bbox to scan)."""
    if region and region.strip().upper() not in ("US", "CONUS"):
        try:
            rs = [rg.get_region(region)]
        except KeyError as e:
            rs = rg.country_regions(region)  # a whole country: "Germany", "BR"
            if not rs:
                raise ToolError("osm_find", str(e)) from e
        if bbox:
            notes.append("bbox ignored: region given")
        box = (
            min(r.bbox[0] for r in rs),
            min(r.bbox[1] for r in rs),
            max(r.bbox[2] for r in rs),
            max(r.bbox[3] for r in rs),
        )
        return (rs[0].id if len(rs) == 1 else rs[0].country), {r.id for r in rs}, box
    if bbox:
        if len(bbox) != 4 or not (bbox[0] < bbox[2] and bbox[1] < bbox[3]):
            raise ToolError("osm_find", "bbox must be [west, south, east, north] with west < east, south < north")
        return "bbox", None, (bbox[0], bbox[1], bbox[2], bbox[3])
    return "CONUS", {r.id for r in rg.regions() if r.conus}, rg.CONUS_BBOX


async def osm_find(
    tags: list[str],
    region: str | None = None,
    bbox: list[float] | None = None,
    limit: int = 50,
    ctx: ToolContext | None = None,
) -> OsmFindResult:
    """Places matching ANY of the tag filters (see parse_conditions) inside a region of the index (`region`, e.g.
    "US-MA", "DE-BY", "NL") or a whole country ("Germany", "BR"), a bbox [west, south, east, north], or (neither)
    all of CONUS. At most `limit` places (random sample).

    Answered by the backend in EARTHGREP_OSM_BACKEND (overpass | postgis); see the module docstring."""
    ctx = resolve(ctx)
    check_tags(tags)
    resolve_area(region, bbox, [])  # input errors are the same for both backends
    if ctx.settings.osm_backend == "postgis":
        from earthgrep_tools import osm_pg

        try:
            return await osm_pg.osm_find_postgis(tags, region, bbox, limit, ctx)
        except osm_pg.PostgisUnavailable as e:
            res = await osm_find_overpass(tags, region, bbox, limit, ctx)
            why = f"PostGIS unavailable ({str(e)[:160]}); answered from Overpass"
            return res.model_copy(update={"fallback": why, "notes": [why, *res.notes]})
    return await osm_find_overpass(tags, region, bbox, limit, ctx)


async def osm_find_overpass(
    tags: list[str],
    region: str | None = None,
    bbox: list[float] | None = None,
    limit: int = 50,
    ctx: ToolContext | None = None,
) -> OsmFindResult:
    """osm_find through the Overpass API."""
    ctx = resolve(ctx)
    s = ctx.settings
    t0 = time.monotonic()
    filters = check_tags(tags)
    limit = max(1, min(int(limit), MAX_LIMIT))
    notes: list[str] = []
    area, keep, box_ = resolve_area(region, bbox, notes)

    seed = key_hash(filters, area, box_)
    deg2 = (box_[2] - box_[0]) * (box_[3] - box_[1])
    chunks = _chunks(box_, keep) if deg2 > CHUNK_ABOVE_DEG2 else [box_]
    complete = True
    if len(chunks) > s.overpass_max_chunks:
        random.Random(seed).shuffle(chunks)
        chunks = chunks[: s.overpass_max_chunks]
        complete = False
        notes.append(f"large area: scanned {len(chunks)} random 5-degree boxes; narrow the region for a full list")

    timeout = int(min(s.overpass_timeout_s, 180))

    async def scan(c: BBox) -> tuple[dict[str, Any], str | None]:
        d, url = await overpass(_area_query(filters, c, timeout), ctx)
        n = _count(d)
        if n is not None and n > sum(el.get("type") != "count" for el in d.get("elements", [])):
            return await overpass(_area_query(filters, c, timeout, geom_cap=None), ctx)  # too many: centres only
        return d, url

    tasks = [asyncio.create_task(scan(c)) for c in chunks]
    try:
        if len(tasks) == 1:
            await asyncio.wait(tasks)
        else:  # chunked: stop at the budget, but always wait for at least one box
            done, _ = await asyncio.wait(tasks, timeout=s.overpass_budget_s)
            if not done:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        late = [t for t in tasks if not t.done()]
        for t in late:
            t.cancel()
        await asyncio.gather(*late, return_exceptions=True)
    finished = [t for t in tasks if t not in late]
    results = [t.result() for t in finished if t.exception() is None]
    failed = [e for t in finished if (e := t.exception()) is not None]
    if not results:
        raise failed[0] if failed else ToolError("osm_find", "no answer from Overpass")
    if failed or late:
        complete = False
        if late:
            notes.append(f"{len(late)} of {len(chunks)} boxes dropped after the {s.overpass_budget_s:.0f} s budget")
        if failed:
            notes.append(f"{len(failed)} of {len(chunks)} boxes failed: {str(failed[0])[:160]}")
    endpoint = next((u for _, u in results if u), None)

    seen: set[tuple[str, int]] = set()
    cands: list[dict[str, Any]] = []
    for d, _ in results:
        for el in d.get("elements", []):
            if el.get("type") not in ("node", "way", "relation"):  # e.g. the `out count` element
                continue
            k = (el["type"], el["id"])
            c = _centre(el)
            if k in seen or c is None:
                continue
            seen.add(k)
            reg = rg.region_of(*c)
            if keep is not None and reg not in keep:
                continue
            cands.append({**el, "_c": c, "_r": reg})
    total = len(cands)
    chosen = _sample(cands, limit, seed)

    outlines: dict[tuple[str, int], Any] = {
        (c["type"], c["id"]): _outline(c) for c in chosen if c["type"] != "node" and ("geometry" in c or "members" in c)
    }
    missing = [c for c in chosen if c["type"] != "node" and (c["type"], c["id"]) not in outlines]
    ids = {t: [c["id"] for c in missing if c["type"] == t] for t in ("way", "relation")}
    if ids["way"] or ids["relation"]:
        try:
            g, _ = await overpass(_geom_query(ids, timeout), ctx)
            for el in g.get("elements", []):
                if el.get("type") in ("way", "relation"):
                    outlines[(el["type"], el["id"])] = _outline(el)
        except ToolError as e:
            notes.append(f"outlines unavailable ({str(e)[:120]}); centres only")

    from shapely.geometry import mapping

    places = []
    for c in chosen:
        poly = outlines.get((c["type"], c["id"]))
        tags_ = {str(k): str(v) for k, v in (c.get("tags") or {}).items()}
        kind = "point" if c["type"] == "node" else ("polygon" if poly is not None else "line")
        places.append(
            Place(
                osm_id=f"{c['type']}/{c['id']}",
                osm_type=c["type"],
                name=tags_.get("name"),
                tags=tags_,
                lon=round(c["_c"][0], 7),
                lat=round(c["_c"][1], 7),
                kind=kind,
                geometry=mapping(simplify_to(poly)) if poly is not None else None,
                area_m2=round(geodesic_area_m2(poly), 1) if poly is not None else None,
                region=c["_r"],
            )
        )
    places.sort(key=lambda p: (p.kind != "polygon", -(p.area_m2 or 0)))
    return OsmFindResult(
        places=places,
        total=total,
        sampled=total > limit,
        complete=complete,
        filters=filters,
        area=area,
        endpoint=endpoint,
        notes=notes,
        ms=int(1000 * (time.monotonic() - t0)),
    )
