r"""seeds-v3-demo.json: one mean query per concept (airport, solar farm) and region, from 4 seed cells in that region.

    gcloud storage rsync --recursive --exclude='.*\.npy$' gs://earthgrep-dev-layers/layers/2024/l40 META
    python -m bench40m.demoseeds --osmref data/osmref --layer-meta META [--n 4] [--out seeds/seeds-v3-demo.json]

Per (concept, region): first the visually confirmed seeds-v2 seeds that lie in the region, then the largest OSM
reference polygons there (bench40m.osmref; features mapped only as a node are skipped) at their representative point
(always inside the polygon), until n seeds. No coordinate is typed in: each comes from seeds-v2 or from OSM. Every
seed is checked to fall on a valid (unmasked) cell of the l40 layer the showdown searches (64-byte range read of the
bucket copy), since the showdown runs unattended and a masked seed would stop every method. (Reading the cell from
the source COGs over HTTPS failed twice on 15 Oct 2026 with truncated responses.)
Map data (c) OpenStreetMap contributors, ODbL.
"""

import argparse
import io
import json
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import geopandas as gpd
import numpy as np
from pyproj import Transformer
from shapely.geometry import Point

from bench40m.seeds import load_seeds
from earthgrep.aef import DIM, MASKED
from earthgrep.layers import list_tiles
from earthgrep_index.layerview import utm_zone

NPY_HEADER_MAX = 4096  # a .npy header is padded to a multiple of 64 bytes; ours are 128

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


def layer_cell_is_valid(meta_dir: Path, read: Callable[[str, int, int], bytes]) -> Callable[[float, float], bool]:
    """Is the l40 cell under a point valid in the layer the showdown searches? Tiles come from the layer's .json
    sidecars in meta_dir (same rule as LayerView.locate); the cell's 64 bytes are read with read(zone/tile.npy,
    start, length) (gcloud range reads of the bucket copy on the Mac; local files in the tests)."""
    tiles = list_tiles(meta_dir)
    data_start: dict[str, int] = {}

    def ok(lat: float, lon: float) -> bool:
        for meta in tiles:
            x, y = Transformer.from_crs(4326, meta.epsg, always_xy=True).transform(lon, lat)
            col, row = ~meta.affine @ (x, y)
            c, r = int(np.floor(col)), int(np.floor(row))
            if 0 <= r < meta.height and 0 <= c < meta.width and meta.zone[:-1] == str(utm_zone(lon)):
                rel = f"{meta.zone}/{meta.tile_id}.npy"
                if rel not in data_start:
                    f = io.BytesIO(read(rel, 0, NPY_HEADER_MAX))
                    if np.lib.format.read_magic(f) == (1, 0):
                        np.lib.format.read_array_header_1_0(f)
                    else:
                        np.lib.format.read_array_header_2_0(f)
                    data_start[rel] = f.tell()
                vec = np.frombuffer(read(rel, data_start[rel] + (r * meta.width + c) * DIM, DIM), np.int8)
                return bool(vec[0] != MASKED)
        return False

    return ok


def gcloud_reader(prefix: str) -> Callable[[str, int, int], bytes]:
    def read(rel: str, start: int, length: int) -> bytes:
        cmd = ["gcloud", "storage", "cat", "-r", f"{start}-{start + length - 1}", f"{prefix}/{rel}"]
        out = subprocess.run(cmd, check=True, capture_output=True).stdout
        if len(out) != length:
            raise OSError(f"{prefix}/{rel}: {len(out)} of {length} bytes")
        return out

    return read


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--osmref", type=Path, required=True)
    p.add_argument("--v2", type=Path, default=Path("seeds/seeds-v2.json"))
    p.add_argument("--v2-check", type=Path, default=Path("seeds/seeds-v2-visual-check.json"))
    p.add_argument("--n", type=int, default=4)
    p.add_argument("--out", type=Path, default=Path("seeds/seeds-v3-demo.json"))
    p.add_argument("--layer-meta", type=Path, required=True, help="local copy of the l40 layer's .json sidecars")
    p.add_argument("--layer-url", default="gs://earthgrep-dev-layers/layers/2024/l40")
    args = p.parse_args()
    v2 = load_seeds(args.v2)
    checks = json.loads(args.v2_check.read_text())["checks"]
    is_valid = layer_cell_is_valid(args.layer_meta, gcloud_reader(args.layer_url))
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
