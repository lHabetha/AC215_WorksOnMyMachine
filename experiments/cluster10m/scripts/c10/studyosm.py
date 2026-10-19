"""Study ground truth: OSM objects of every study class, and OSM context polygons, inside the 178 subset tiles.

    osmium extract -p area.geojson us-latest.osm.pbf -o subset.osm.pbf          (Geofabrik US extract, 14 Oct 2026)
    osmium tags-filter subset.osm.pbf <class tags>   -o classes.osm.pbf
    osmium tags-filter subset.osm.pbf <context tags> -o context.osm.pbf
    python -m c10.studyosm --dir DIR     -> DIR/classes.parquet, context.parquet, osm-summary.json

Classes (tags): see CLASSES. Polygons (closed ways, multipolygons) are kept as they are; features mapped as a node
become a 10 m circle (the plan's "points buffered ~10 m"); open ways are dropped. A feature belongs to the subset
when its representative point lies in a subset tile. Solar plants are split by area (< 1 ha, 1-10 ha, > 10 ha);
pitches are kept as one class plus tennis / baseball / soccer (by the sport tag). Context: landuse, natural,
leisure, amenity, man_made, power, aeroway, major roads and non-generic building values, for the false-positive
analysis. Map data (c) OpenStreetMap contributors, ODbL.
"""

import argparse
import json
import subprocess
from collections.abc import Callable
from pathlib import Path

import geopandas as gpd
import numpy as np
import shapely
from shapely.geometry import shape

from bench40m.osmref import osm_id

BUF_M = 10.0


def _sport(t: dict, s: str) -> bool:
    return t.get("leisure") == "pitch" and s in t.get("sport", "").split(";")


CLASSES: dict[str, Callable[[dict], bool]] = {
    "airport": lambda t: t.get("aeroway") == "aerodrome",
    "solar": lambda t: t.get("power") == "plant" and t.get("plant:source") == "solar",
    "pitch": lambda t: t.get("leisure") == "pitch",
    "pitch_tennis": lambda t: _sport(t, "tennis"),
    "pitch_baseball": lambda t: _sport(t, "baseball"),
    "pitch_soccer": lambda t: _sport(t, "soccer"),
    "wind_turbine": lambda t: t.get("power") == "generator" and t.get("generator:source") == "wind",
    "storage_tank": lambda t: t.get("man_made") == "storage_tank",
    "silo": lambda t: t.get("man_made") == "silo",
    "greenhouse": lambda t: t.get("building") == "greenhouse" or t.get("landuse") == "greenhouse_horticulture",
    "wastewater_plant": lambda t: t.get("man_made") == "wastewater_plant",
    "substation": lambda t: t.get("power") == "substation",
    "swimming_pool": lambda t: t.get("leisure") == "swimming_pool",
    "parking": lambda t: t.get("amenity") == "parking",
    "golf_course": lambda t: t.get("leisure") == "golf_course",
}
CONTEXT_KEYS = ("landuse", "natural", "leisure", "amenity", "man_made", "power", "aeroway", "highway", "building")


def export(pbf: Path) -> Path:
    out = pbf.with_suffix(".geojsonseq")
    if not out.exists():
        subprocess.run(["osmium", "export", str(pbf), "-f", "geojsonseq", "--format-option=print_record_separator=false",
                        "--add-unique-id=type_id", "-o", str(out), "--overwrite"], check=True)
    return out


def geometry(rec: dict):
    g = rec["geometry"]
    if g["type"] in ("Polygon", "MultiPolygon"):
        return shape(g), False
    if g["type"] == "Point":
        return shape(g), True
    return None, False


def to_frame(rows: list[dict]) -> gpd.GeoDataFrame:
    """WGS84 frame; points become 10 m circles (buffered in EPSG:5070), area in m2 from EPSG:5070."""
    gdf = gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4326")
    alb = gdf.to_crs("EPSG:5070")
    pts = alb["from_point"].to_numpy()
    geoms = alb.geometry.to_numpy()
    geoms[pts] = shapely.buffer(geoms[pts], BUF_M, quad_segs=4)
    alb = alb.set_geometry(geoms)
    alb = alb[alb.is_valid & ~alb.is_empty]
    alb["area_m2"] = alb.area
    return alb.to_crs("EPSG:4326")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--dir", type=Path, required=True)
    args = p.parse_args()
    area = gpd.read_file(args.dir / "area.geojson").geometry.iloc[0]
    rows = []
    for line in export(args.dir / "classes.osm.pbf").read_text().splitlines():
        rec = json.loads(line)
        tags = rec["properties"]
        groups = [c for c, f in CLASSES.items() if f(tags)]
        if not groups:
            continue
        geom, pt = geometry(rec)
        if geom is None:
            continue
        for g in groups:
            rows.append({"cls": g, "osm": osm_id(rec["id"]), "name": tags.get("name", ""), "from_point": pt,
                         "geometry": geom})
    cls = to_frame(rows)
    cls = cls[cls.geometry.representative_point().within(area)].reset_index(drop=True)
    solar = cls[cls["cls"] == "solar"].copy()
    bins = np.where(solar["area_m2"] < 1e4, "solar_lt1ha", np.where(solar["area_m2"] <= 1e5, "solar_1to10ha", "solar_gt10ha"))
    solar["cls"] = bins
    cls = gpd.GeoDataFrame(pd_concat([cls[cls["cls"] != "solar"], solar]), crs="EPSG:4326").reset_index(drop=True)
    cls.to_parquet(args.dir / "classes.parquet")
    ctx_rows = []
    for line in export(args.dir / "context.osm.pbf").read_text().splitlines():
        rec = json.loads(line)
        tags = rec["properties"]
        kv = {k: tags[k] for k in CONTEXT_KEYS if k in tags}
        if not kv:
            continue
        geom, pt = geometry(rec)
        if geom is None:
            continue
        ctx_rows.append({"osm": osm_id(rec["id"]), "tags": json.dumps(kv), "from_point": pt, "geometry": geom})
    ctx = to_frame(ctx_rows)
    ctx = ctx[ctx.geometry.representative_point().within(area)].reset_index(drop=True)
    ctx.to_parquet(args.dir / "context.parquet")
    summary = {}
    for c, g in cls.groupby("cls"):
        a = g["area_m2"].to_numpy()
        summary[c] = {"objects": len(g), "from_point": int(g["from_point"].sum()),
                      "area_m2_percentiles": {str(q): round(float(np.percentile(a, q)), 1) for q in (5, 25, 50, 75, 95)}}
    (args.dir / "osm-summary.json").write_text(json.dumps({"classes": summary, "context_features": len(ctx)}, indent=1))
    print(json.dumps({c: v["objects"] for c, v in summary.items()}))


def pd_concat(frames: list) -> object:
    import pandas as pd

    return pd.concat(frames, ignore_index=True)


if __name__ == "__main__":
    main()
