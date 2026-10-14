"""Checks on an ingested layer (PLAN Task 5): totals from the sidecars, stored cells against direct reads of the
source COG overview, cells outside their UTM zone's band, and a layer manifest.

    python -m bench40m.verify --year 2024 --level 40 --spot 20 [--data-dir /mnt/data]
"""

import argparse
import json
import time
from dataclasses import asdict
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.windows import Window

from bench40m import runinfo
from earthgrep.aef import GDAL_ENV
from earthgrep.config import Settings
from earthgrep.layers import list_tiles, masked_rows, open_vectors
from earthgrep.levels import factor
from earthgrep_index.layerview import LayerView, split_ids


def layer_totals(layer_dir: Path) -> dict:
    metas = list_tiles(layer_dir)
    cells = sum(m.n_cells for m in metas)
    valid = sum(m.valid_cells for m in metas)
    return {"tiles": len(metas), "cells": cells, "valid": valid, "masked": cells - valid}


def _overview_level(level_m: int) -> int:
    """rasterio overview_level 0 is the 1/2 overview, so level l (factor f = l/10) is overview log2(f) - 1."""
    return int(np.log2(factor(level_m))) - 1


def _source_cell(url: str, level_m: int, row: int, col: int) -> np.ndarray:
    with rasterio.Env(**GDAL_ENV), rasterio.open(url, overview_level=_overview_level(level_m)) as src:
        return src.read(window=Window(col, row, 1, 1))[:, 0, 0]


def _source_cell_at(url: str, level_m: int, lat: float, lon: float) -> tuple[int, int, np.ndarray]:
    """Locate the point with rasterio's own transform of the COG overview: an independent path from LayerView."""
    with rasterio.Env(**GDAL_ENV), rasterio.open(url, overview_level=_overview_level(level_m)) as src:
        x, y = Transformer.from_crs(4326, src.crs, always_xy=True).transform(lon, lat)
        row, col = src.index(x, y)
        return row, col, src.read(window=Window(col, row, 1, 1))[:, 0, 0]


def spot_check(layer_dir: Path, n: int, seed: int, points: list[tuple[float, float]]) -> list[dict]:
    """n random valid cells, then the cell under each (lat, lon): stored int8 vector == COG overview vector."""
    layer = LayerView(layer_dir)
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        t = int(rng.integers(len(layer.tiles)))
        meta, vec = layer.tiles[t], layer.vectors(t)
        offset = int(rng.choice(np.flatnonzero(~masked_rows(vec))))
        row, col = divmod(offset, meta.width)
        src = _source_cell(meta.source_url, meta.level_m, row, col)
        out.append(
            {
                "kind": "random",
                "tile": meta.tile_id,
                "row": row,
                "col": col,
                "match": bool(np.array_equal(vec[offset], src)),
            }
        )
    for lat, lon in points:
        t, offset = (int(v[0]) for v in split_ids(np.array([layer.locate(lat, lon)])))
        meta = layer.tiles[t]
        row, col = divmod(offset, meta.width)
        src_row, src_col, src = _source_cell_at(meta.source_url, meta.level_m, lat, lon)
        out.append(
            {
                "kind": "point",
                "lat": lat,
                "lon": lon,
                "tile": meta.tile_id,
                "row": row,
                "col": col,
                "match": bool((row, col) == (src_row, src_col) and np.array_equal(layer.vectors(t)[offset], src)),
            }
        )
    return out


def zone_overlap(layer_dir: Path) -> dict:
    """Valid cells whose centre lies outside their tile's UTM zone band (6 degrees of longitude). D6 measured that
    CONUS tiles never reach outside their band, so this should be 0; any such cell would duplicate a neighbour zone."""
    outside, edge_tiles = 0, 0
    for meta in list_tiles(layer_dir):
        z = int(meta.zone[:-1])
        west, east = -180 + 6 * (z - 1), -180 + 6 * z
        w, _, e, _ = meta.wgs84_bounds()
        if west <= w and e <= east:
            continue
        edge_tiles += 1
        valid = np.flatnonzero(~masked_rows(open_vectors(layer_dir, meta)))
        x, y = meta.cell_xy(valid)
        lon, _ = Transformer.from_crs(meta.epsg, 4326, always_xy=True).transform(x, y)
        outside += int(((lon < west) | (lon >= east)).sum())
    return {"outside_band": outside, "tiles_crossing_band_edge": edge_tiles}


def write_manifest(layer_dir: Path) -> Path:
    metas = list_tiles(layer_dir)
    tiles = [asdict(m) | {"wgs84_bounds": m.wgs84_bounds()} for m in metas]
    path = Path(layer_dir) / "manifest.json"
    path.write_text(json.dumps({"tiles": tiles, "totals": layer_totals(layer_dir)}, indent=1))
    return path


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--data-dir", type=Path, default=Settings().data_dir)
    p.add_argument("--year", type=int, default=2024)
    p.add_argument("--level", type=int, default=40)
    p.add_argument("--spot", type=int, default=20, help="random valid cells to compare with the source COG")
    p.add_argument("--seed", type=int, default=0)
    args = p.parse_args()
    layer_dir = args.data_dir / "layers" / str(args.year) / f"l{args.level}"
    run_id, run_dir = runinfo.start(vars(args) | {"data_dir": str(args.data_dir)}, args.data_dir, "verify")
    t0 = time.time()
    res = {"run_id": run_id, "layer": str(layer_dir), "totals": layer_totals(layer_dir)}
    t1 = time.time()
    res["spot_check"] = spot_check(layer_dir, args.spot, args.seed, points=[])
    res["spot_check_all_match"] = all(r["match"] for r in res["spot_check"])
    t2 = time.time()
    res["zone_overlap"] = zone_overlap(layer_dir)
    t3 = time.time()
    res["manifest"] = str(write_manifest(layer_dir))
    (run_dir / "verify.json").write_text(json.dumps(res, indent=1))
    runinfo.finish(
        run_dir, {"totals_s": round(t1 - t0, 1), "spot_s": round(t2 - t1, 1), "overlap_s": round(t3 - t2, 1)}
    )
    print(json.dumps({k: res[k] for k in ("run_id", "totals", "spot_check_all_match", "zone_overlap")}))


if __name__ == "__main__":
    main()
