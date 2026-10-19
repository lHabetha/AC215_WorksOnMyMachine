"""OSM reference objects for the showdown's real-world check: airports and solar plants in the contiguous US.

    python -m bench40m.osmref --pbf data/cache/geofabrik/us-latest.osm.pbf --out-dir data/osmref
    # on the Mac, needs osmium-tool (brew install osmium-tool); the VM restores the output from the bucket

From the Geofabrik US extract (https://download.geofabrik.de/north-america/us-latest.osm.pbf) with osmium, the
repo's route for bulk OSM (CLAUDE.md); the public Overpass servers were "at capacity" for CONUS-wide queries on
15 Oct 2026. No run-time API: the showdown pipeline only reads the files written here.
- airport: aeroway=aerodrome with an iata tag (the airports a person would name; test 6 used the same filter),
- solar: power=plant with plant:source=solar (utility-scale plants; panels on roofs are power=generator).
osmium assembles closed ways and multipolygon relations into areas (inner rings as holes); features mapped only as a
node become a circle of `node_radius_m` (1 km for airports, 100 m for solar plants); open ways are dropped. A feature
is kept when its representative point lies in the CONUS box (earthgrep.regions) and not in Canada or Mexico (Natural
Earth 1:10m; Geofabrik's US boundary is padded). Not earthgrep.regions.conus_land: its 1:110m coastline put 53
coastal airports (LAX among them) offshore; at 1:110m the border also cut off Sault Ste. Marie and Houlton.
Map data (c) OpenStreetMap contributors, ODbL.
"""

import argparse
import hashlib
import json
import subprocess
from collections.abc import Callable, Iterable
from pathlib import Path

import geopandas as gpd
import numpy as np
from shapely import affinity
from shapely.geometry import Point, Polygon, box, shape
from shapely.geometry.base import BaseGeometry

from earthgrep.config import Settings
from earthgrep.regions import REGIONS

NE_10M_URL = "https://naturalearth.s3.amazonaws.com/10m_cultural/ne_10m_admin_0_countries.zip"
TAG_FILTER = ["nwr/aeroway=aerodrome", "nwr/power=plant"]  # osmium tags-filter: a superset of both concepts


def is_airport(tags: dict) -> bool:
    return tags.get("aeroway") == "aerodrome" and bool(tags.get("iata"))


def is_solar(tags: dict) -> bool:
    return tags.get("power") == "plant" and tags.get("plant:source") == "solar"


CONCEPTS: dict[str, tuple[Callable[[dict], bool], float]] = {
    "airport": (is_airport, 1000.0),
    "solar_farm": (is_solar, 100.0),
}


def osm_id(fid: str) -> str:
    """osmium export --add-unique-id=type_id ids: n/w/r plus id; areas are a + 2*way id or 2*relation id + 1."""
    kind, n = fid[0], int(fid[1:])
    if kind == "a":
        return f"{'relation' if n % 2 else 'way'}/{n // 2}"
    return f"{ {'n': 'node', 'w': 'way', 'r': 'relation'}[kind] }/{n}"


def _circle(lon: float, lat: float, radius_m: float) -> Polygon:
    dlat = radius_m / 111_320
    dlon = radius_m / (111_320 * np.cos(np.radians(lat)))
    return affinity.scale(Point(lon, lat).buffer(1.0, 32), xfact=dlon, yfact=dlat)


def to_features(records: Iterable[dict], keep: Callable[[dict], bool], node_radius_m: float) -> list[dict]:
    """GeoJSON records of `osmium export` -> polygons of the features whose tags `keep` accepts."""
    out = []
    for rec in records:
        tags, gtype = rec["properties"], rec["geometry"]["type"]
        if not keep(tags) or gtype not in ("Point", "Polygon", "MultiPolygon"):
            continue
        from_node = gtype == "Point"
        geom = _circle(*rec["geometry"]["coordinates"], node_radius_m) if from_node else shape(rec["geometry"])
        if geom.is_valid and not geom.is_empty:
            out.append(
                {
                    "osm": osm_id(rec["id"]),
                    "name": tags.get("name", ""),
                    "iata": tags.get("iata", ""),
                    "from_node": from_node,
                    "geometry": geom,
                }
            )
    return out


def neighbours(cache_dir: Path) -> BaseGeometry:
    """Canada and Mexico (Natural Earth 1:10m admin-0), cached."""
    path = Path(cache_dir) / "ne_10m_can_mex.parquet"
    if not path.exists():
        ne = gpd.read_file(NE_10M_URL)
        path.parent.mkdir(parents=True, exist_ok=True)
        ne[ne.ADMIN.isin(["Canada", "Mexico"])][["ADMIN", "geometry"]].to_parquet(path)
    return gpd.read_parquet(path).union_all()


def in_conus(feats: gpd.GeoDataFrame, exclude: BaseGeometry) -> gpd.GeoDataFrame:
    """Features whose representative point lies in the CONUS box and not in `exclude`."""
    rp = feats.geometry.representative_point()
    return feats[rp.within(box(*REGIONS["conus"])) & ~rp.within(exclude)]


def export(pbf: Path, work_dir: Path) -> Path:
    """osmium tags-filter + export to GeoJSON lines (cached next to the extract)."""
    filtered = work_dir / f"{pbf.name.removesuffix('.osm.pbf')}-showdown.osm.pbf"
    lines = filtered.with_suffix(".geojsonseq")
    if not lines.exists():
        subprocess.run(["osmium", "tags-filter", str(pbf), *TAG_FILTER, "-o", str(filtered), "--overwrite"], check=True)
        subprocess.run(
            [
                "osmium",
                "export",
                str(filtered),
                "-f",
                "geojsonseq",
                "--format-option=print_record_separator=false",
                "--add-unique-id=type_id",
                "-o",
                str(lines),
                "--overwrite",
            ],
            check=True,
        )
    return lines


def _md5(path: Path) -> str:
    h = hashlib.md5(usedforsecurity=False)  # compared with the .md5 Geofabrik publishes
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 24), b""):
            h.update(block)
    return h.hexdigest()


def build(pbf: Path, cache_dir: Path, out_dir: Path) -> dict:
    exclude = neighbours(cache_dir)
    lines = export(pbf, pbf.parent)
    records = [json.loads(line) for line in lines.read_text().splitlines()]
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = ["osmium", "fileinfo", "-g", "header.option.osmosis_replication_timestamp", str(pbf)]
    summary: dict = {
        "attribution": "Map data (c) OpenStreetMap contributors, ODbL.",
        "source": {
            "file": pbf.name,
            "bytes": pbf.stat().st_size,
            "md5": _md5(pbf),
            "osm_replication_timestamp": subprocess.run(
                stamp, check=True, capture_output=True, text=True
            ).stdout.strip(),
            "tags_filter": TAG_FILTER,
        },
        "concepts": {},
    }
    for concept, (keep, radius) in CONCEPTS.items():
        feats = to_features(records, keep, radius)
        gdf = gpd.GeoDataFrame(feats, geometry="geometry", crs="EPSG:4326")
        kept = in_conus(gdf, exclude)
        kept.to_parquet(out_dir / f"{concept}.parquet")
        summary["concepts"][concept] = {
            "features": len(feats),
            "in_conus": len(kept),
            "from_node": int(kept["from_node"].sum()),
            "node_radius_m": radius,
        }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1))
    return summary


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--pbf", type=Path, required=True)
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--cache-dir", type=Path, default=Settings().cache_dir)
    args = p.parse_args()
    print(json.dumps(build(args.pbf, args.cache_dir, args.out_dir), indent=1))


if __name__ == "__main__":
    main()
