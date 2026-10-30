"""Forest-loss truth for change queries ("became deforested since 2020"): Hansen Global Forest Change per 40 m cell,
and forest seeds from OSM. The deforestation counterpart of USPVDB for solar (plan §6).

    uv run python -m multiyear_ne.forest fetch     # Hansen tiles -> $EG_LABELS/hansen/
    uv run python -m multiyear_ne.forest truth     # -> $EG_WORK/forest/<REGION>.npz, summary JSON
    uv run python -m multiyear_ne.forest seeds     # OSM forest seeds in NY/NJ/PA -> $EG_WORK/forest/seeds.parquet

Hansen GFC-2025-v1.13 (download page https://storage.googleapis.com/earthenginepartners-hansen/GFC-2025-v1.13/
download.html, read 28 Oct 2026): 10 x 10 degree granules named by their top-left corner; `treecover2000` is canopy
closure of vegetation taller than 5 m in 2000, 0-100 %; `lossyear` is 0 (no loss) or 1-25 for a stand-replacing loss
detected primarily in 2001-2025 (the page's "1-20" is a leftover; its own text says 2001-2025). 2011-2025 were made
with an updated method; we only use loss after 2017. Grid and pixel size come from each file's transform. Licence
CC BY 4.0; credit "Source: Hansen/UMD/Google/USGS/NASA" (Hansen et al. 2013, Science 342: 850-53).

Per 40 m cell, Hansen is sampled at five points (the centre and the four points 10 m in from the cell's corners,
in the zone's UTM CRS): `loss_n` = samples with any loss, `lossyear` = the most common loss year among them (ties:
earliest; 0 if none), `tc2000` = mean tree cover. A cell "lost forest between A and B" when loss_n >= 3 and
A < lossyear < B (the D11 year rule: a loss in year A or B may or may not show in that year's annual layer); it is
"stable forest" when tc2000 >= 60 and loss_n = 0. Both rules are [decision] for this experiment, not a spec.

Seeds: OSM `landuse=forest` / `natural=wood` polygons of 2-50 ha in NY/NJ/PA (held out from New England, like the
solar seeds), read from the shared PostGIS database (`$OSM_DSN`, infra/aws/research/AGENTS.md), kept only when
Hansen agrees they are stable forest (mean tc2000 >= 70, no loss sample in any cell). OSM data (c) OpenStreetMap
contributors (ODbL).
"""

import argparse
import json
import os
import urllib.request
from collections.abc import Iterator

import geopandas as gpd
import numpy as np
import psycopg
import rasterio
import shapely
from pyproj import Transformer

from earthgrep.grid import unpack
from earthgrep.runlog import get_logger, run
from multiyear_ne.layers import NE, WORK, YEARS, Shard
from multiyear_ne.truth import LABELS, zone_cells

log = get_logger("multiyear-ne")
VERSION = "GFC-2025-v1.13"
URL = f"https://storage.googleapis.com/earthenginepartners-hansen/{VERSION}/Hansen_{VERSION}_{{layer}}_{{tile}}.tif"
TILES = ("50N_080W", "50N_070W")  # 40-50 N, 80-70 W and 70-60 W: all of New England and most of NY/NJ/PA
LAYERS = ("lossyear", "treecover2000")
HANSEN = LABELS / "hansen"
OUT = WORK / "forest"
SEED_REGIONS = ("US-NY", "US-NJ", "US-PA")
OFFSETS = ((0, 0), (-10, -10), (-10, 10), (10, -10), (10, 10))  # metres from the 40 m cell centre
CHUNK = 1 << 22


def fetch() -> None:
    HANSEN.mkdir(parents=True, exist_ok=True)
    for tile in TILES:
        for layer in LAYERS:
            url = URL.format(layer=layer, tile=tile)
            path = HANSEN / url.rsplit("/", 1)[1]
            if not path.exists():
                tmp = path.with_suffix(".part")
                urllib.request.urlretrieve(url, tmp)
                tmp.rename(path)
            log.info("hansen tile", extra={"file": path.name, "bytes": path.stat().st_size})


class Hansen:
    """All TILES of both layers in memory (about 1.6 GB per tile and layer), sampled by lon/lat."""

    def __init__(self) -> None:
        self.tiles = []
        for tile in TILES:
            arrays, transform = {}, None
            for layer in LAYERS:
                with rasterio.open(HANSEN / f"Hansen_{VERSION}_{layer}_{tile}.tif") as src:
                    arrays[layer] = src.read(1)
                    transform = src.transform
            assert transform is not None
            self.tiles.append((transform, arrays))

    def sample(self, lon: np.ndarray, lat: np.ndarray) -> dict[str, np.ndarray]:
        """lossyear and treecover2000 at each point; points outside every tile get lossyear 0, treecover 255."""
        out = {"lossyear": np.zeros(len(lon), np.uint8), "treecover2000": np.full(len(lon), 255, np.uint8)}
        for t, arrays in self.tiles:
            col = np.floor((lon - t.c) / t.a).astype(np.int64)
            row = np.floor((lat - t.f) / t.e).astype(np.int64)
            h, w = arrays["lossyear"].shape
            ok = (col >= 0) & (col < w) & (row >= 0) & (row < h)
            for layer in LAYERS:
                out[layer][ok] = arrays[layer][row[ok], col[ok]]
        return out


def zones(ids: np.ndarray) -> Iterator[tuple[np.ndarray, int, np.ndarray, np.ndarray]]:
    """(positions, EPSG, cell-centre x, y) for each UTM zone among the ids (all 40 m cells)."""
    head = ids >> np.uint64(48)
    for h in np.unique(head):
        pos = np.flatnonzero(head == h)
        cell = unpack(int(h) << 48)
        col = (ids[pos] & np.uint64((1 << 24) - 1)).astype(np.float64)
        row = ((ids[pos] >> np.uint64(24)) & np.uint64((1 << 24) - 1)).astype(np.float64)
        x0, y0 = cell.centre_xy()  # centre of row 0, col 0
        yield pos, cell.epsg, x0 + col * cell.level_m, y0 + row * cell.level_m


def cell_truth(hansen: Hansen, ids: np.ndarray) -> dict[str, np.ndarray]:
    """loss_n, lossyear, tc2000 (uint8) per 40 m cell id."""
    n = len(ids)
    loss_n, tc = np.zeros(n, np.uint8), np.zeros(n, np.float32)
    years = np.zeros((n, len(OFFSETS)), np.uint8)
    for pos, epsg, x, y in zones(ids):
        to_wgs = Transformer.from_crs(epsg, 4326, always_xy=True)
        for i in range(0, len(pos), CHUNK):
            p, cx, cy = pos[i : i + CHUNK], x[i : i + CHUNK], y[i : i + CHUNK]
            for k, (dx, dy) in enumerate(OFFSETS):
                lon, lat = to_wgs.transform(cx + dx, cy + dy)
                s = hansen.sample(np.asarray(lon), np.asarray(lat))
                years[p, k] = s["lossyear"]
                loss_n[p] += s["lossyear"] > 0
                tc[p] += np.where(s["treecover2000"] == 255, 0, s["treecover2000"]) / len(OFFSETS)
    # most common non-zero loss year per cell, ties to the earliest
    lossyear, best = np.zeros(n, np.uint8), np.zeros(n, np.uint8)
    for k in range(len(OFFSETS)):
        yk = years[:, k]
        c = np.where(yk > 0, (years == yk[:, None]).sum(axis=1), 0).astype(np.uint8)
        better = (c > best) | ((c == best) & (c > 0) & (yk < lossyear))
        lossyear[better], best[better] = yk[better], c[better]
    return {"loss_n": loss_n, "lossyear": lossyear, "tc2000": np.round(tc).astype(np.uint8)}


def lost(t: dict[str, np.ndarray], a: int, b: int) -> np.ndarray:
    y = t["lossyear"].astype(np.int64) + 2000
    return (t["loss_n"] >= 3) & (y > a) & (y < b)


def stable(t: dict[str, np.ndarray]) -> np.ndarray:
    return (t["tc2000"] >= 60) & (t["loss_n"] == 0)


def truth() -> None:
    hansen = Hansen()
    OUT.mkdir(parents=True, exist_ok=True)
    with run() as run_id:
        summary: dict = {"run_id": run_id, "version": VERSION, "regions": {}}
        for region in NE:
            ids = Shard(YEARS[-1], region).ids()
            ids.sort()
            t = cell_truth(hansen, ids)
            np.savez(OUT / f"{region}.npz", ids=ids, **t)
            y = t["lossyear"][t["loss_n"] >= 3].astype(np.int64) + 2000
            summary["regions"][region] = {
                "cells": len(ids),
                "stable_forest": int(stable(t).sum()),
                "loss_n3_by_year": {str(k): int((y == k).sum()) for k in range(2001, 2026)},
                "lost_2020_2025": int(lost(t, 2020, 2025).sum()),
                "lost_2017_2025": int(lost(t, 2017, 2025).sum()),
            }
            log.info(
                "forest truth",
                extra={
                    "region": region,
                    **{k: v for k, v in summary["regions"][region].items() if k != "loss_n3_by_year"},
                },
            )
        path = OUT / f"truth-{run_id}.json"
        path.write_text(json.dumps(summary, indent=1))
        print(path)


SEED_SQL = """
SELECT p.osm_type, p.osm_id, p.tags ->> 'leaf_type' AS leaf_type, p.area_m2, ST_AsBinary(p.geom) AS wkb
FROM osm_polygons p, regions r
WHERE r.id = %(region)s AND p.tags @> %(tag)s::jsonb AND p.area_m2 BETWEEN 2e4 AND 5e5 AND p.geom && r.geom
  AND ST_Intersects(r.geom, ST_Point((ST_XMin(p.geom) + ST_XMax(p.geom)) / 2,
                                     (ST_YMin(p.geom) + ST_YMax(p.geom)) / 2, 4326))
"""


def osm_polygons(tags: list[str]) -> gpd.GeoDataFrame:
    """OSM polygons of 2-50 ha with any of `tags` (JSON objects) in SEED_REGIONS, one row per OSM object."""
    rows = []
    with psycopg.connect(os.environ["OSM_DSN"]) as con:
        for region in SEED_REGIONS:
            for tag in tags:
                got = con.execute(SEED_SQL, {"region": region, "tag": tag}).fetchall()
                rows += [(region, *r) for r in got]
                log.info("osm polygons", extra={"region": region, "tag": tag, "polygons": len(got)})
    return gpd.GeoDataFrame(
        [r[:5] for r in rows],
        columns=["region", "osm_type", "osm_id", "leaf_type", "area_m2"],
        geometry=[shapely.from_wkb(bytes(r[5])) for r in rows],
        crs=4326,
    ).drop_duplicates(["osm_type", "osm_id"], ignore_index=True)


def polygon_cells(geom: shapely.Geometry) -> np.ndarray:
    """40 m cell ids of a WGS84 polygon, in the UTM zone of its centroid."""
    zone = int((geom.centroid.x + 180) // 6) + 1
    return zone_cells(gpd.GeoSeries([geom], crs=4326).to_crs(32600 + zone).iloc[0], zone)


def seeds(n: int, draw: int) -> None:
    g = osm_polygons(['{"landuse": "forest"}', '{"natural": "wood"}'])
    hansen = Hansen()
    order = np.random.default_rng(draw).permutation(len(g))
    keep, cells = [], []
    for i in order:
        c = polygon_cells(g.geometry.iloc[i])
        t = cell_truth(hansen, c)
        if t["tc2000"].mean() >= 70 and (t["loss_n"] == 0).all():  # points outside the tiles count as 0 cover
            keep.append(i)
            cells.append(c)
            if len(keep) == n:
                break
    if not keep:
        raise SystemExit(f"no seed among {len(g)} OSM polygons is stable forest in Hansen")
    s = g.iloc[keep].reset_index(drop=True)
    s["cells"] = [c.tolist() for c in cells]
    s["draw"] = draw
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"seeds-draw{draw}.parquet"
    s.to_parquet(path)
    log.info(
        "forest seeds",
        extra={
            "candidates": len(g),
            "tried": int(order.tolist().index(keep[-1]) + 1),
            "kept": len(s),
            "by_region": s["region"].value_counts().to_dict(),
        },
    )
    print(path)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("step", choices=["fetch", "truth", "seeds"])
    p.add_argument("--n", type=int, default=30, help="seeds: how many")
    p.add_argument("--draw", type=int, default=0, help="seeds: random draw")
    args = p.parse_args()
    if args.step == "fetch":
        fetch()
    elif args.step == "truth":
        truth()
    else:
        seeds(args.n, args.draw)


if __name__ == "__main__":
    main()
