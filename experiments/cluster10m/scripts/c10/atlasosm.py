"""Atlas P1: every OSM feature in the subset tiles with a concept-defining tag.

    (Mac) osmium tags-filter subset.osm.pbf nwr/landuse nwr/leisure ... -o tags.osm.pbf  -> bucket atlas/labels/
    (VM)  python -m c10.atlasosm      -> DATA/labels/osm-features.parquet (osmium export + a parallel parse)

Keys: KEYS; building only large types (industrial, warehouse, commercial, retail, barn, greenhouse, hangar, school,
hospital, church, office, manufacture, storage_tank, silo, service, stadium, sports_centre, grandstand, parking,
transportation, train_station, university, college, cowshed, stable, chicken_coop, data_center, supermarket, hotel).

Columns: osm (type/id), tags (JSON of the KEYS present), from_point, lat/lon (representative point), area_m2
(EPSG:5070; 0 for points), geometry (WGS84: polygons as mapped, points as points; open ways dropped). Only features
whose representative point lies in a subset tile (study area.geojson). Source: Geofabrik US extract of 14 Oct 2026
20:21 UTC (md5 092d023e...). Map data (c) OpenStreetMap contributors, ODbL.
"""

import json
import shutil
import subprocess
from multiprocessing import get_context
from pathlib import Path

import geopandas as gpd
import numpy as np
from shapely.geometry import shape

from bench40m.osmref import osm_id
from c10.common import DATA, fetch, log, upload

KEYS = ("landuse", "leisure", "natural", "man_made", "power", "amenity", "aeroway", "building", "sport", "waterway",
        "plant:source", "generator:source", "crop", "golf")


def parse(lines: list[str]) -> list[dict]:
    rows = []
    for line in lines:
        rec = json.loads(line)
        g = rec["geometry"]["type"]
        if g not in ("Polygon", "MultiPolygon", "Point"):
            continue
        tags = {k: v for k, v in rec["properties"].items() if k in KEYS}
        if tags:
            rows.append({"osm": osm_id(rec["id"]), "tags": json.dumps(tags, sort_keys=True), "from_point": g == "Point",
                         "geometry": shape(rec["geometry"])})
    return rows


def chunks(path: Path, n: int = 200_000):
    with path.open() as fh:
        buf = []
        for line in fh:
            buf.append(line)
            if len(buf) == n:
                yield buf
                buf = []
        if buf:
            yield buf


def main() -> None:
    d = DATA / "labels"
    d.mkdir(parents=True, exist_ok=True)
    pbf = d / "tags.osm.pbf"
    if not fetch("labels/tags.osm.pbf", pbf):
        raise FileNotFoundError("atlas/labels/tags.osm.pbf")
    if not shutil.which("osmium"):
        subprocess.run(["sudo", "apt-get", "install", "-y", "-q", "osmium-tool"], check=True, capture_output=True)
    seq = d / "tags.geojsonseq"
    if not seq.exists():
        subprocess.run(["osmium", "export", str(pbf), "-f", "geojsonseq", "--format-option=print_record_separator=false",
                        "--add-unique-id=type_id", "-o", str(seq), "--overwrite"], check=True)
    area = gpd.read_file(DATA / "osm" / "area.geojson").geometry.iloc[0]
    rows = []
    with get_context("fork").Pool(48) as pool:
        for part in pool.imap(parse, chunks(seq), chunksize=1):
            rows += part
    log("parsed", features=len(rows))
    gdf = gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4326")
    gdf = gdf[gdf.is_valid & ~gdf.is_empty]
    rep = gdf.geometry.representative_point()
    gdf = gdf[rep.within(area)].copy()
    rep = gdf.geometry.representative_point()
    gdf["lat"], gdf["lon"] = rep.y.to_numpy(), rep.x.to_numpy()
    gdf["area_m2"] = np.where(gdf["from_point"], 0.0, gdf.to_crs("EPSG:5070").area.to_numpy())
    gdf = gdf.reset_index(drop=True)
    gdf.to_parquet(d / "osm-features.parquet")
    upload(d / "osm-features.parquet", "labels/osm-features.parquet")
    seq.unlink()
    log("done", features=len(gdf), points=int(gdf["from_point"].sum()))


if __name__ == "__main__":
    main()
