"""Seeds and queries for the benchmark (PLAN Task 7): a versioned JSON of seed points, each from OpenStreetMap or an
existing feasibility test (never typed-in coordinates), and the queries built from them.

    python -m bench40m.seeds build --out seeds/seeds-v2.json [--cache-dir data/cache]
    python -m bench40m.seeds confirm --seeds seeds/seeds-v2.json --visual-check seeds/seeds-v2-visual-check.json \
        --out seeds/seeds-v2-queries.json

Rare concepts: solar farms (the 8 Esri-verified seeds of experiments/first-tests/test4_seed_search.py), airports
(test 6's OSM aerodrome table: polygon, IATA code, not closed, not military), data centres, quarries, greenhouses.
Common concepts: cropland, forest, suburb. For the OSM concepts each of five fixed boxes contributes one closed
way: the one with the largest bounding box whose polygon covers at least `min_ha`. The seed is the polygon's
representative point, which always lies inside it. Overpass is used only for these small queries (CLAUDE.md), with
bounded, logged retries and a cache.
"""

import argparse
import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import requests
from pyproj import Geod
from shapely.geometry import Polygon

from earthgrep.aef import MASKED
from earthgrep.config import Settings
from earthgrep.links import gmaps_link
from earthgrep.runlog import get_logger
from earthgrep_index.layerview import LayerView, dequantise_rows, split_ids

log = get_logger("seeds")

# The same endpoints as test 6 (experiments/first-osm-tests/osm.py): on 24 Sep and again on 14 Oct 2026 the main
# server answered 504 under load. A retry moves to the next server, and every retry is logged.
OVERPASS_SERVERS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]
# overpass-api.de answers 406 to the default python-requests agent (14 Oct 2026); test 6 used the same style.
USER_AGENT = "earthgrep-bench40m/0.1 (AC215 student project)"
AERODROMES = Path(__file__).resolve().parents[3] / "first-osm-tests" / "data" / "aerodromes.parquet"

# Five rough WGS84 boxes (west, south, east, north) spread over CONUS; query regions, not seed coordinates.
BOXES = {
    "california": (-122.5, 33.5, -117.0, 38.5),
    "texas": (-100.0, 29.0, -94.0, 33.5),
    "midwest": (-91.0, 38.5, -85.0, 42.5),
    "southeast": (-85.5, 27.0, -80.0, 34.0),
    "northeast": (-80.0, 39.5, -73.5, 43.0),
}
# Common land cover has thousands of polygons per box: query a box-centred sub-box, widened in these steps until a
# polygon qualifies (the California box centre lies in the Central Valley: no 2 ha forest within 0.25 deg).
COMMON_SUBBOX_DEG = (0.5, 1.0, 2.0)

# Test 4's solar seeds, verbatim (experiments/first-tests/test4_seed_search.py SEEDS, confirmed on Esri imagery).
SOLAR = [
    ("Topaz Solar Farm, San Luis Obispo Co. CA", 35.3795, -120.0607),
    ("California Valley Solar Ranch, CA", 35.36875, -120.03263),
    ("Antelope Valley / Solar Star area, Kern Co. CA", 34.8343, -118.3926),
    ("small array near Edwards AFB, Kern Co. CA", 35.02344, -118.02206),
    ("Desert Sunlight, Riverside Co. CA", 33.82907, -115.39675),
    ("Copper Mountain, Boulder City NV", 35.77917, -114.98947),
    ("Mesquite Solar, Arlington AZ", 33.34250, -112.92950),
    ("Agua Caliente, Dateland AZ", 32.96678, -113.49126),
]

# concept -> (rarity, Overpass tag filters (any of), minimum area in hectares)
OSM_CONCEPTS = {
    "data_center": ("rare", ['["telecom"="data_center"]', '["building"="data_center"]'], 1.0),
    "quarry": ("rare", ['["landuse"="quarry"]'], 2.0),
    "greenhouse": ("rare", ['["landuse"="greenhouse_horticulture"]'], 2.0),
    "cropland": ("common", ['["landuse"="farmland"]'], 2.0),
    "forest": ("common", ['["landuse"="forest"]', '["natural"="wood"]'], 2.0),
    "suburb": ("common", ['["landuse"="residential"]'], 2.0),
}
GEOD = Geod(ellps="WGS84")
# v1: min_ha on the bounding box; v2: min_ha on the polygon, both OSM snapshots recorded (14 Oct 2026)
SEEDS_VERSION = 2


def overpass(
    query: str, cache_dir: Path, servers: list[str] = OVERPASS_SERVERS, tries: int = 6, require_elements: bool = False
) -> dict:
    """POST a query; cached by its hash and server list. Retries only on HTTP 429/5xx and timeouts, each retry logged
    and sent to the next of `servers`. The answer records the server that gave it (`_server`): mirrors can answer
    from OSM snapshots months old (seen 14 Oct 2026: 6 May to 28 Jul on overpass.private.coffee, which fronts several
    backends), so a follow-up query goes to the same server and each seed records its snapshots.
    An answer with a "runtime error" remark (e.g. a timeout: partial elements) raises and is not cached, as does an
    empty answer when require_elements is set."""
    key = hashlib.sha256((query + "|" + "|".join(servers)).encode()).hexdigest()[:16]
    path = cache_dir / "overpass" / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text())
    for attempt in range(1, tries + 1):
        try:
            url = servers[(attempt - 1) % len(servers)]
            r = requests.post(url, data={"data": query}, headers={"User-Agent": USER_AGENT}, timeout=200)
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.HTTPError(f"HTTP {r.status_code}", response=r)
            r.raise_for_status()
            break
        except (requests.HTTPError, requests.Timeout, requests.ConnectionError) as e:
            if attempt == tries or (
                isinstance(e, requests.HTTPError)
                and e.response is not None
                and 400 <= e.response.status_code < 500
                and e.response.status_code != 429
            ):
                raise
            log.warning("overpass retry", extra={"attempt": attempt, "server": url, "error": repr(e)})
            time.sleep(10 * attempt)
    data = r.json() | {"_server": url}
    if "error" in data.get("remark", ""):
        raise ValueError(f"{url}: {data['remark']}")
    if require_elements and not data["elements"]:
        osm_base = data.get("osm3s", {}).get("timestamp_osm_base")
        raise ValueError(f"no elements from {url} (OSM base {osm_base}) for: {query}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    time.sleep(2)  # be polite to the public endpoint between uncached queries
    return data


def _bbox_ha(b: dict) -> float:
    lons = [b["minlon"], b["maxlon"], b["maxlon"], b["minlon"]]
    lats = [b["minlat"], b["minlat"], b["maxlat"], b["maxlat"]]
    return abs(GEOD.polygon_area_perimeter(lons, lats)[0]) / 1e4


def pick_largest(cands: list[dict], n: int, min_ha: float) -> list[dict]:
    """Largest n candidates of at least min_ha; equal areas ordered by OSM id, so the pick is deterministic."""
    ok = [c for c in cands if c["ha"] >= min_ha]
    return sorted(ok, key=lambda c: (-c["ha"], c["osm"]))[:n]


def polygon_ha(ring: list[tuple[float, float]]) -> float:
    """Geodesic area of a closed (lon, lat) ring in hectares."""
    lons, lats = zip(*ring, strict=True)
    return abs(GEOD.polygon_area_perimeter(lons, lats)[0]) / 1e4


def _osm_seed(concept: str, box_name: str, cache_dir: Path) -> dict:
    """The closed way with the largest bounding box whose polygon covers at least min_ha. Candidates are ranked by
    bounding box (cheap: `out tags bb`); a polygon is never larger than its box, so smaller boxes are skipped.
    Rare concepts search the whole box, common ones a centred sub-box (COMMON_SUBBOX_DEG, widened step by step)."""
    rarity, _, min_ha = OSM_CONCEPTS[concept]
    w, s, e, n = BOXES[box_name]
    if rarity == "rare":
        return _largest_way(concept, (w, s, e, n), f"box {box_name}", cache_dir)
    cx, cy = (w + e) / 2, (s + n) / 2
    for size in COMMON_SUBBOX_DEG:
        h = size / 2
        try:
            return _largest_way(
                concept, (cx - h, cy - h, cx + h, cy + h), f"{size} deg sub-box of {box_name}", cache_dir
            )
        except LookupError:
            log.info("widening sub-box", extra={"concept": concept, "box": box_name, "from_deg": size})
    raise ValueError(f"no closed {concept} way of >= {min_ha} ha within {COMMON_SUBBOX_DEG[-1]} deg of {box_name}")


def _largest_way(concept: str, bbox: tuple[float, float, float, float], where: str, cache_dir: Path) -> dict:
    """Raises LookupError when no way in bbox qualifies."""
    rarity, filters, min_ha = OSM_CONCEPTS[concept]
    w, s, e, n = bbox
    union = "".join(f"way{f}({s},{w},{n},{e});" for f in filters)
    answer = overpass(f"[out:json][timeout:180];({union});out tags bb;", cache_dir)
    server, cand_base = answer["_server"], answer.get("osm3s", {}).get("timestamp_osm_base")
    cands = [
        {"osm": f"way/{el['id']}", "ha": _bbox_ha(el["bounds"]), "name": el.get("tags", {}).get("name")}
        for el in answer["elements"]
        if "bounds" in el
    ]
    for c in pick_largest(cands, n=len(cands), min_ha=min_ha):
        way_id = c["osm"].split("/")[1]
        geo = overpass(
            f"[out:json][timeout:60];way({way_id});out geom;", cache_dir, servers=[server], require_elements=True
        )
        ring = [(p["lon"], p["lat"]) for p in geo["elements"][0]["geometry"]]
        if len(ring) < 4 or ring[0] != ring[-1] or polygon_ha(ring) < min_ha:
            continue
        pt = Polygon(ring).representative_point()
        return {
            "concept": concept,
            "rarity": rarity,
            "lat": round(pt.y, 6),
            "lon": round(pt.x, 6),
            "source": f"OpenStreetMap {c['osm']} ({c['name'] or 'unnamed'}), largest qualifying in {where}",
            "osm": c["osm"],
            "osm_server": server,
            # a server URL can front several backends: record the snapshot the point was computed from, and the
            # snapshot the candidates were ranked on
            "osm_base": geo.get("osm3s", {}).get("timestamp_osm_base"),
            "osm_base_candidates": cand_base,
            "area_ha": round(polygon_ha(ring), 1),
            "area_ha_bbox": round(c["ha"], 1),
        }
    raise LookupError(f"no closed {concept} way of >= {min_ha} ha in {where}")


def _airport_seed(box_name: str) -> dict:
    """Test 6's candidate filter on its cached OSM aerodrome table; the IATA airport nearest the box centre."""
    import geopandas as gpd

    g = gpd.read_parquet(AERODROMES)
    bad = g.aerodrome_type.fillna("").str.contains("heli|military|seaplane|water|balloon|glider", case=False)
    g = g[(g.osm_type != "node") & ~g.closed & g.military.isna() & ~bad & g.iata.notna()]
    w, s, e, n = BOXES[box_name]
    g = g[(g.lon >= w) & (g.lon <= e) & (g.lat >= s) & (g.lat <= n)]
    d = np.hypot(g.lon - (w + e) / 2, g.lat - (s + n) / 2)
    r = g.iloc[int(np.argmin(d.values))]
    return {
        "concept": "airport",
        "rarity": "rare",
        "lat": float(r.lat),
        "lon": float(r.lon),
        "source": f"OpenStreetMap {r.osm_type}/{r.osm_id} ({r['name']}, IATA {r.iata}) via test 6's "
        f"aerodromes.parquet centroid, nearest IATA airport to the {box_name} box centre",
        "osm": f"{r.osm_type}/{r.osm_id}",
    }


def make_queries(seeds: list[dict]) -> list[dict]:
    """Per concept: the normalised mean of all its seeds, the single cells of its first two seeds, and for rare
    concepts a leave-first-out mean (does the mean generalise to a site it was not built from?)."""
    out = []
    for concept in dict.fromkeys(s["concept"] for s in seeds):
        mine = [s for s in seeds if s["concept"] == concept]
        ids = [s["seed_id"] for s in mine]
        rarity = mine[0]["rarity"]
        out.append(
            {"query_id": f"{concept}-mean", "concept": concept, "rarity": rarity, "kind": "mean", "seed_ids": ids}
        )
        out += [
            {"query_id": f"{concept}-cell-{i}", "concept": concept, "rarity": rarity, "kind": "cell", "seed_ids": [sid]}
            for i, sid in enumerate(ids[:2])
        ]
        if rarity == "rare":
            out.append(
                {
                    "query_id": f"{concept}-mean-loo",
                    "concept": concept,
                    "rarity": rarity,
                    "kind": "mean_loo",
                    "seed_ids": ids[1:],
                }
            )
    return out


def build_seeds(cache_dir: Path) -> dict:
    seeds = [
        {
            "concept": "solar_farm",
            "rarity": "rare",
            "lat": lat,
            "lon": lon,
            "source": f"test 4 seed (Esri-verified 24 Sep 2026): {name}",
            "osm": None,
        }
        for name, lat, lon in SOLAR
    ]
    seeds += [_airport_seed(b) for b in BOXES]
    seeds += [_osm_seed(c, b, cache_dir) for c in OSM_CONCEPTS for b in BOXES]
    counts: dict[str, int] = {}
    for s in seeds:
        counts[s["concept"]] = counts.get(s["concept"], 0) + 1
        s["seed_id"] = f"{s['concept']}-{counts[s['concept']] - 1}"
        s["gmaps"] = gmaps_link(s["lat"], s["lon"])
    return {
        "version": SEEDS_VERSION,
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "attribution": "Map data (c) OpenStreetMap contributors, ODbL.",
        "boxes": BOXES,
        "seeds": seeds,
        "queries": make_queries(seeds),
    }


def load_seeds(path: Path) -> dict:
    return json.loads(Path(path).read_text())


def query_vectors(seeds: dict, layer: LayerView) -> tuple[list[str], np.ndarray]:
    """(query ids, unit float32 (nq, 64)). A seed contributes the de-quantised vector of the cell under it; a seed
    on a masked cell or outside the layer raises with its seed_id."""
    vec = {}
    for s in seeds["seeds"]:
        try:
            iid = layer.locate(s["lat"], s["lon"])
        except ValueError as e:
            raise ValueError(f"seed {s['seed_id']}: {e}") from e
        t, off = (int(v[0]) for v in split_ids(np.array([iid])))
        raw = layer.vectors(t)[off]
        if raw[0] == MASKED:
            raise ValueError(f"seed {s['seed_id']} at ({s['lat']}, {s['lon']}) is on a masked cell")
        vec[s["seed_id"]] = dequantise_rows(raw[None])[0].astype(np.float64)
    ids, rows = [], []
    for q in seeds["queries"]:
        v = np.mean([vec[sid] for sid in q["seed_ids"]], axis=0)
        ids.append(q["query_id"])
        rows.append(v / np.linalg.norm(v))
    return ids, np.asarray(rows, np.float32)


def confirmed_query_set(seeds: list[dict], checks: dict) -> list[dict]:
    """All-seeds queries (make_queries, set "all") plus the same kinds built from the visually confirmed seeds only
    (set "confirmed"): a mean needs >= 2 ok seeds, a leave-one-out mean >= 3; single cells are the first two ok seeds.
    A confirmed query with the same seeds as an all-seeds query is listed once, in both sets."""
    out = [q | {"sets": ["all"]} for q in make_queries(seeds)]
    index = {(q["concept"], q["kind"], tuple(q["seed_ids"])): q for q in out}
    for concept in dict.fromkeys(s["concept"] for s in seeds):
        mine = [s for s in seeds if s["concept"] == concept]
        ok = [s["seed_id"] for s in mine if checks[s["seed_id"]]["status"] == "ok"]
        rarity = mine[0]["rarity"]
        wanted = [("cell", [sid], f"{concept}-ok-cell-{i}") for i, sid in enumerate(ok[:2])]
        if len(ok) >= 2:
            wanted.insert(0, ("mean", ok, f"{concept}-ok-mean"))
        if rarity == "rare" and len(ok) >= 3:
            wanted.append(("mean_loo", ok[1:], f"{concept}-ok-mean-loo"))
        for kind, ids, qid in wanted:
            key = (concept, kind, tuple(ids))
            if key in index:
                index[key]["sets"].append("confirmed")
            else:
                q = {
                    "query_id": qid,
                    "concept": concept,
                    "rarity": rarity,
                    "kind": kind,
                    "seed_ids": ids,
                    "sets": ["confirmed"],
                }
                index[key] = q
                out.append(q)
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build a seeds file from the test seeds and OpenStreetMap")
    b.add_argument("--out", type=Path, required=True)
    b.add_argument("--cache-dir", type=Path, default=Settings().cache_dir)
    c = sub.add_parser("confirm", help="derive the query file with all-seeds and visually-confirmed queries")
    c.add_argument("--seeds", type=Path, required=True)
    c.add_argument("--visual-check", type=Path, required=True)
    c.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    if args.cmd == "build":
        data = build_seeds(args.cache_dir)
    else:
        from bench40m.pca import load_visual_check

        base = load_seeds(args.seeds)
        checks = load_visual_check(args.visual_check, args.seeds, base)
        data = base | {
            "derived_from": [args.seeds.name, args.visual_check.name],
            "queries": confirmed_query_set(base["seeds"], checks),
        }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, indent=1))
    print(f"{len(data['seeds'])} seeds, {len(data['queries'])} queries -> {args.out}")


if __name__ == "__main__":
    main()
