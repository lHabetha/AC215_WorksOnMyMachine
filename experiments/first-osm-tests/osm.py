"""OpenStreetMap access for the feasibility tests.

Routes, in the order we ended up relying on them (24 Sep 2026):
  1. Overpass (`overpass()`, `fetch_all_aerodromes()`): bulk centroids + tags in 5x5 degree chunks; chunks that
     time out are split in four. Worked, but the public servers were overloaded and it took ~1 h with retries.
  2. Main OSM API v0.6 (`osm_api_full()`, `fetch_geometry()`): one call per selected element, ~0.5 s, never failed.
     Used for the outlines of the shortlisted airports.
  3. `fetch_airside()` (Overpass, runways/taxiways/aprons) and `overture_aerodromes()` (Overture GeoParquet via
     DuckDB) are implemented but were not used in test 6.
All responses are cached under data/osm/ so reruns are free.

Rules learned 24 Sep 2026: `out center tags;` for ways/relations answers in ~1 s per 1x2 degree box;
asking for `bb` (bounding boxes) times out on every public server. So: centroids + tags in bulk,
geometry (`out geom`) only for the handful of elements we select.
OSM data (c) OpenStreetMap contributors, ODbL.
"""
from __future__ import annotations

import hashlib, json, time
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import requests
from shapely.geometry import Point, Polygon, LineString, MultiPolygon
from shapely.ops import polygonize, unary_union

HERE = Path(__file__).resolve().parent
CACHE = HERE / "data" / "osm"
SERVERS = ["https://overpass.private.coffee/api/interpreter",   # answered during the 24 Sep 2026 overload; main server 504'd
           "https://overpass-api.de/api/interpreter",
           "https://maps.mail.ru/osm/tools/overpass/api/interpreter"]
UA = "earthgrep-feasibility/0.1 (AC215 student project)"
CONUS = (24.4, -125.0, 49.4, -66.9)          # south, west, north, east
OSM_ATTRIBUTION = "Map data (c) OpenStreetMap contributors, ODbL."
_last_call = 0.0


def overpass(query: str, pace_s: float = 2.0, tries: int = 4) -> dict:
    """POST an Overpass QL query; cache by hash under data/osm/; rotate servers on 429/504/timeouts."""
    global _last_call
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / (hashlib.sha1(query.encode()).hexdigest()[:16] + ".json")
    if f.exists():
        return json.loads(f.read_text())
    err = None
    for attempt in range(tries):
        url = SERVERS[attempt % len(SERVERS)]
        wait = max(0.0, pace_s - (time.time() - _last_call))
        time.sleep(wait)
        try:
            _last_call = time.time()
            r = requests.post(url, data={"data": query}, headers={"User-Agent": UA}, timeout=240)
            if r.status_code == 200:
                d = r.json()
                f.write_text(json.dumps(d))
                return d
            err = f"{url} -> HTTP {r.status_code}"
        except Exception as e:  # timeouts, bad JSON
            err = f"{url} -> {type(e).__name__}: {e}"
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"overpass failed after {tries} tries: {err}")


def _chunks(bbox=CONUS, step=5.0):
    s, w, n, e = bbox
    for lat in np.arange(s, n, step):
        for lon in np.arange(w, e, step):
            yield (lat, lon, min(lat + step, n), min(lon + step, e))


def _aerodrome_query(s, w, n, e):
    return (f'[out:json][timeout:120];(node["aeroway"="aerodrome"]({s},{w},{n},{e});'
            f'way["aeroway"="aerodrome"]({s},{w},{n},{e});relation["aeroway"="aerodrome"]({s},{w},{n},{e}););out center tags;')


def _fetch_box(s, w, n, e, verbose, depth=0):
    """Fetch one box; if Overpass keeps timing out, split it into four and recurse (down to 0.625 degrees)."""
    try:
        d = overpass(_aerodrome_query(s, w, n, e), tries=2)
        if verbose:
            print(f"  {'  '*depth}box ({s:.2f},{w:.2f})-({n:.2f},{e:.2f}) -> {len(d['elements'])} elements", flush=True)
        return d["elements"]
    except RuntimeError as err:
        if depth >= 3:
            raise
        if verbose:
            print(f"  {'  '*depth}box ({s:.2f},{w:.2f})-({n:.2f},{e:.2f}) failed ({str(err)[-40:]}); splitting", flush=True)
        mlat, mlon = (s + n) / 2, (w + e) / 2
        out = []
        for bs, bw, bn, be in ((s, w, mlat, mlon), (s, mlon, mlat, e), (mlat, w, n, mlon), (mlat, mlon, n, e)):
            out += _fetch_box(bs, bw, bn, be, verbose, depth + 1)
        return out


def fetch_all_aerodromes(bbox=CONUS, step=5.0, verbose=True) -> gpd.GeoDataFrame:
    """Every node/way/relation tagged aeroway=aerodrome in the box: centroid + tags. Chunks that time out are split."""
    rows = []
    for (s, w, n, e) in _chunks(bbox, step):
        for el in _fetch_box(s, w, n, e, verbose):
            t = el.get("tags", {})
            c = el.get("center", el)
            if "lat" not in c:
                continue
            rows.append(dict(osm_type=el["type"], osm_id=el["id"], lat=c["lat"], lon=c["lon"],
                             name=t.get("name"), iata=t.get("iata"), icao=t.get("icao"),
                             aerodrome_type=t.get("aerodrome:type"), military=t.get("military"),
                             closed=any(k in t for k in ("disused", "abandoned", "disused:aeroway", "abandoned:aeroway"))
                                    or t.get("aerodrome:status") in ("closed", "abandoned") or t.get("closed") == "yes"))
    df = pd.DataFrame(rows).drop_duplicates(["osm_type", "osm_id"])
    return gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(df.lon, df.lat), crs="EPSG:4326")


def _poly_from_geom(el) -> Polygon | MultiPolygon | None:
    """Build a polygon from an `out geom` element (closed way or multipolygon relation)."""
    if el["type"] == "way":
        pts = [(p["lon"], p["lat"]) for p in el.get("geometry", [])]
        if len(pts) >= 4 and pts[0] == pts[-1]:
            return Polygon(pts)
        return Polygon(pts) if len(pts) >= 3 else None
    if el["type"] == "relation":
        lines = []
        for m in el.get("members", []):
            if m["type"] == "way" and m.get("role") in ("outer", "") and "geometry" in m:
                lines.append(LineString([(p["lon"], p["lat"]) for p in m["geometry"]]))
        polys = list(polygonize(unary_union(lines))) if lines else []
        if polys:
            return unary_union(polys)
        pts = [(p["lon"], p["lat"]) for m in el.get("members", []) for p in m.get("geometry", [])]
        return Point(pts[0]).buffer(0) if len(pts) < 3 else unary_union([Point(p) for p in pts]).convex_hull
    return None


def osm_api_full(osm_type: str, osm_id: int) -> dict:
    """Main OSM API v0.6: element with all its nodes (and member ways for relations). Cached."""
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"api_{osm_type}_{osm_id}.json"
    if f.exists():
        return json.loads(f.read_text())
    url = f"https://api.openstreetmap.org/api/0.6/{osm_type}/{osm_id}/full.json"
    for attempt in range(3):
        r = requests.get(url, headers={"User-Agent": UA}, timeout=60)
        if r.status_code == 200:
            f.write_text(r.text); time.sleep(0.2)
            return r.json()
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"OSM API {url} -> HTTP {r.status_code}")


def _poly_from_full(d: dict, osm_type: str, osm_id: int):
    nodes = {el["id"]: (el["lon"], el["lat"]) for el in d["elements"] if el["type"] == "node"}
    ways = {el["id"]: [nodes[n] for n in el["nodes"] if n in nodes] for el in d["elements"] if el["type"] == "way"}
    if osm_type == "way":
        pts = ways.get(osm_id, [])
        return Polygon(pts) if len(pts) >= 3 else None
    rel = next((el for el in d["elements"] if el["type"] == "relation" and el["id"] == osm_id), None)
    if rel is None:
        return None
    lines = [LineString(ways[m["ref"]]) for m in rel.get("members", [])
             if m["type"] == "way" and m.get("role") in ("outer", "") and len(ways.get(m["ref"], [])) >= 2]
    polys = list(polygonize(unary_union(lines))) if lines else []
    if polys:
        return unary_union(polys)
    pts = [p for w in ways.values() for p in w]
    return unary_union([Point(p) for p in pts]).convex_hull if len(pts) >= 3 else None


def fetch_geometry(elements: list[tuple[str, int]], verbose=True) -> dict[tuple[str, int], Polygon | MultiPolygon]:
    """Polygons for chosen (osm_type, osm_id) ways/relations via the main OSM API (Overpass-independent)."""
    out = {}
    for k, (t, n) in enumerate(elements):
        try:
            g = _poly_from_full(osm_api_full(t, n), t, n)
            if g is not None and not g.is_empty:
                out[(t, n)] = g
        except Exception as e:
            if verbose:
                print(f"  outline {t}/{n} failed: {e}", flush=True)
        if verbose and (k + 1) % 50 == 0:
            print(f"  outlines: {k+1}/{len(elements)}", flush=True)
    return out


def fetch_airside(bounds: tuple[float, float, float, float]) -> gpd.GeoDataFrame:
    """Runway / taxiway / apron ways inside (west, south, east, north) with geometry."""
    w, s, e, n = bounds
    d = overpass(f'[out:json][timeout:120];way["aeroway"~"^(runway|taxiway|apron)$"]({s},{w},{n},{e});out geom;')
    rows = []
    for el in d["elements"]:
        pts = [(p["lon"], p["lat"]) for p in el.get("geometry", [])]
        if len(pts) < 2:
            continue
        kind = el["tags"].get("aeroway")
        closed = len(pts) >= 4 and pts[0] == pts[-1]
        geom = Polygon(pts) if (closed and (kind == "apron" or el["tags"].get("area") == "yes")) else LineString(pts)
        rows.append(dict(osm_id=el["id"], kind=kind, geometry=geom))
    return gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4326") if rows else gpd.GeoDataFrame(columns=["osm_id", "kind", "geometry"], geometry="geometry", crs="EPSG:4326")


def overture_aerodromes(release="2026-09-23.0", bbox=CONUS) -> pd.DataFrame:
    """Fallback: Overture Maps base/infrastructure (OSM-derived) airports via DuckDB with bbox pushdown."""
    import duckdb
    s, w, n, e = bbox
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2';")
    q = f"""SELECT id, names.primary AS name, subtype, class, bbox.xmin AS xmin, bbox.ymin AS ymin, bbox.xmax AS xmax, bbox.ymax AS ymax
            FROM read_parquet('s3://overturemaps-us-west-2/release/{release}/theme=base/type=infrastructure/*', hive_partitioning=1)
            WHERE subtype = 'airport' AND bbox.xmin > {w} AND bbox.xmax < {e} AND bbox.ymin > {s} AND bbox.ymax < {n}"""
    return con.execute(q).df()
