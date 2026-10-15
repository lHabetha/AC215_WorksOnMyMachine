"""seeds-v3-demo.json: one mean query per concept (airport, solar farm) and region, from 4 seed cells in that region.

    python -m bench40m.demoseeds --osmref data/osmref [--n 4] [--out seeds/seeds-v3-demo.json]

Per (concept, region): first the visually confirmed seeds-v2 seeds that lie in the region, then the largest OSM
reference polygons there (bench40m.osmref; features mapped only as a node are skipped) at their representative point
(always inside the polygon), until n seeds. No coordinate is typed in: each comes from seeds-v2 or from OSM. Every
seed is checked to fall on a valid (unmasked) l40 cell by reading that cell from the COG's 1/4 overview, since the
showdown runs unattended and a masked seed would stop every method. Map data (c) OpenStreetMap contributors, ODbL.
"""

import argparse
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import geopandas as gpd
from shapely.geometry import Point

from bench40m.seeds import load_seeds
from earthgrep.aef import MASKED, find_tile, load_index
from earthgrep.config import Settings

# (west, south, east, north), WGS84: query regions, not seed coordinates
REGIONS = {
    "desert_southwest": (-117.5, 31.3, -108.5, 37.0),
    "midwest_farmland": (-97.5, 38.0, -84.0, 44.0),
    "northeast": (-80.5, 39.5, -69.5, 45.0),
    "humid_southeast": (-88.0, 26.5, -76.0, 35.0),
    "mountain_west": (-117.0, 38.5, -104.0, 49.0),
}
CONCEPTS = ("airport", "solar_farm")


def _inside(bbox: tuple[float, float, float, float], lat: float, lon: float) -> bool:
    w, s, e, n = bbox
    return w <= lon <= e and s <= lat <= n


def pick(
    concept: str,
    region: str,
    bbox: tuple[float, float, float, float],
    confirmed: list[dict],
    ref: gpd.GeoDataFrame,
    n: int,
    is_valid: Callable[[float, float], bool],
    round_to: int = 5,
) -> list[dict]:
    seeds = [
        {
            "seed_id": s["seed_id"],
            "lat": s["lat"],
            "lon": s["lon"],
            "source": f"seeds-v2: {s['source']}",
            "osm": s.get("osm"),
            "visual_check": "ok",
        }
        for s in confirmed
        if _inside(bbox, s["lat"], s["lon"]) and is_valid(s["lat"], s["lon"])
    ][:n]
    pts = ref.geometry.representative_point()
    cand = ref[~ref["from_node"] & pts.apply(lambda p: _inside(bbox, p.y, p.x))]
    cand = cand.assign(area=cand.to_crs("EPSG:5070").area).sort_values("area", ascending=False)
    for _, row in cand.iterrows():
        if len(seeds) >= n:
            break
        if any(row.geometry.contains(Point(s["lon"], s["lat"])) for s in seeds):
            continue
        p = row.geometry.representative_point()
        lat, lon = round(p.y, round_to), round(p.x, round_to)
        if not is_valid(lat, lon):
            continue
        label = f"{row['name']}, IATA {row['iata']}" if row.get("iata") else row["name"]
        seeds.append(
            {
                "seed_id": f"{concept}-{region}-{len(seeds)}",
                "lat": lat,
                "lon": lon,
                "source": f"OpenStreetMap {row['osm']} ({label}), representative point",
                "osm": row["osm"],
                "visual_check": "unchecked",
            }
        )
    return [s | {"concept": concept, "rarity": "rare", "region": region} for s in seeds]


def make_queries(seeds: list[dict]) -> list[dict]:
    groups: dict[tuple[str, str], list[str]] = {}
    for s in seeds:
        groups.setdefault((s["concept"], s["region"]), []).append(s["seed_id"])
    return [
        {"query_id": f"{c}-{r}", "concept": c, "rarity": "rare", "region": r, "kind": "mean", "seed_ids": ids}
        for (c, r), ids in groups.items()
    ]


def l40_cell_is_valid(idx: gpd.GeoDataFrame) -> Callable[[float, float], bool]:
    from bench40m.verify import _source_cell_at

    def ok(lat: float, lon: float) -> bool:
        try:
            tile = find_tile(idx, lat, lon, 2024)
        except ValueError:
            return False
        _, _, vec = _source_cell_at(tile.url, 40, lat, lon)
        return bool(vec[0] != MASKED)

    return ok


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--osmref", type=Path, required=True)
    p.add_argument("--v2", type=Path, default=Path("seeds/seeds-v2.json"))
    p.add_argument("--v2-check", type=Path, default=Path("seeds/seeds-v2-visual-check.json"))
    p.add_argument("--n", type=int, default=4)
    p.add_argument("--out", type=Path, default=Path("seeds/seeds-v3-demo.json"))
    p.add_argument("--cache-dir", type=Path, default=Settings().cache_dir)
    args = p.parse_args()
    v2 = load_seeds(args.v2)
    checks = json.loads(args.v2_check.read_text())["checks"]
    is_valid = l40_cell_is_valid(load_index(args.cache_dir))
    seeds = []
    for concept in CONCEPTS:
        ref = gpd.read_parquet(args.osmref / f"{concept}.parquet")
        confirmed = [s for s in v2["seeds"] if s["concept"] == concept and checks[s["seed_id"]]["status"] == "ok"]
        for region, bbox in REGIONS.items():
            got = pick(concept, region, bbox, confirmed, ref, args.n, is_valid)
            if len(got) < 3:
                raise ValueError(f"{concept} in {region}: only {len(got)} valid seeds")
            seeds += got
    out = {
        "version": 3,
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "attribution": "Map data (c) OpenStreetMap contributors, ODbL.",
        "osmref": json.loads((args.osmref / "summary.json").read_text()),
        "regions": REGIONS,
        "seeds": seeds,
        "queries": make_queries(seeds),
    }
    args.out.write_text(json.dumps(out, indent=1))
    print(json.dumps({q["query_id"]: len(q["seed_ids"]) for q in out["queries"]}))


if __name__ == "__main__":
    main()
