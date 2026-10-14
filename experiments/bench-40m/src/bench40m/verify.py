"""Checks on an ingested layer (PLAN Task 5): totals from the sidecars, stored cells against direct reads of the
source COG overview, cells outside their UTM zone's band, and a layer manifest.

    python -m bench40m.verify --year 2024 --level 40 --spot 20 [--seeds seeds/seeds-v2.json] [--data-dir /mnt/data]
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
from earthgrep.aef import GDAL_ENV, MASKED
from earthgrep.config import Settings
from earthgrep.layers import list_tiles, masked_rows
from earthgrep.levels import overview_index
from earthgrep_index.layerview import LayerView, dequantise_rows, split_ids


def layer_totals(layer_dir: Path) -> dict:
    metas = list_tiles(layer_dir)
    cells = sum(m.n_cells for m in metas)
    valid = sum(m.valid_cells for m in metas)
    return {"tiles": len(metas), "cells": cells, "valid": valid, "masked": cells - valid}


def _overview_level(level_m: int) -> int:
    """rasterio overview_level 0 is the 1/2 overview, i.e. earthgrep.levels.overview_index 1."""
    k = overview_index(level_m)
    if k < 1:
        raise ValueError(f"l{level_m} is the full-resolution image, not an overview")
    return k - 1


def _source_cell(url: str, level_m: int, row: int, col: int) -> np.ndarray:
    with rasterio.Env(**GDAL_ENV), rasterio.open(url, overview_level=_overview_level(level_m)) as src:
        return src.read(window=Window(col, row, 1, 1))[:, 0, 0]


def _source_cell_at(url: str, level_m: int, lat: float, lon: float) -> tuple[int, int, np.ndarray]:
    """Locate the point with rasterio's own transform of the COG overview: an independent path from LayerView."""
    with rasterio.Env(**GDAL_ENV), rasterio.open(url, overview_level=_overview_level(level_m)) as src:
        x, y = Transformer.from_crs(4326, src.crs, always_xy=True).transform(lon, lat)
        row, col = src.index(x, y)
        return row, col, src.read(window=Window(col, row, 1, 1))[:, 0, 0]


def spot_check(layer_dir: Path, n: int, seed: int, points: list[tuple[str, float, float]]) -> list[dict]:
    """n random valid cells, then the cell under each (point_id, lat, lon): stored int8 vector == COG overview
    vector. A point outside the layer or on a masked cell raises with its id (PLAN Review Focus 2)."""
    layer = LayerView(layer_dir)
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        t = int(rng.integers(len(layer.tiles)))
        meta, vec = layer.tiles[t], layer.vectors(t)
        valid = np.flatnonzero(~masked_rows(vec))
        if not len(valid):
            raise ValueError(f"tile {meta.tile_id} has no valid cell to spot-check")
        offset = int(rng.choice(valid))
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
    for pid, lat, lon in points:
        try:
            iid = layer.locate(lat, lon)
        except ValueError as e:
            raise ValueError(f"point {pid}: {e}") from e
        t, offset = (int(v[0]) for v in split_ids(np.array([iid])))
        meta = layer.tiles[t]
        if layer.vectors(t)[offset][0] == MASKED:
            raise ValueError(f"point {pid} at ({lat}, {lon}) is on a masked cell of tile {meta.tile_id}")
        row, col = divmod(offset, meta.width)
        src_row, src_col, src = _source_cell_at(meta.source_url, meta.level_m, lat, lon)
        out.append(
            {
                "kind": "point",
                "id": pid,
                "lat": lat,
                "lon": lon,
                "tile": meta.tile_id,
                "row": row,
                "col": col,
                "match": bool((row, col) == (src_row, src_col) and np.array_equal(layer.vectors(t)[offset], src)),
            }
        )
    return out


def outside_zone_band(zone: str, lon: np.ndarray) -> np.ndarray:
    """True where a longitude lies outside the 6-degree band of UTM zone `zone` (e.g. "11N": [-120, -114))."""
    z = int(zone[:-1])
    west, east = -180 + 6 * (z - 1), -180 + 6 * z
    return (lon < west) | (lon >= east)


def out_of_band_ids(layer: LayerView, ids: np.ndarray) -> np.ndarray:
    """For internal ids: is the cell an out-of-band duplicate (D12), i.e. its centre outside its tile's zone band?"""
    tiles, _ = split_ids(ids)
    _, lon = layer.latlon(ids)
    out = np.zeros(len(ids), bool)
    for t in np.unique(tiles):
        sel = tiles == t
        out[sel] = outside_zone_band(layer.tiles[int(t)].zone, lon[sel])
    return out


def zone_overlap(layer_dir: Path, sample: int, seed: int) -> dict:
    """Valid cells whose centre lies outside their tile's UTM zone band (6 degrees of longitude), how far outside,
    and, for a random sample of them, whether the tile of the zone that does contain the point (LayerView.locate,
    CONTEXT 5.2 rule) holds a valid cell there too, i.e. whether the cell is a duplicate.
    D6 states that no CONUS tile reaches outside its band; this measures it at cell level."""
    layer = LayerView(layer_dir)
    edge_tiles, tiles_out = 0, 0
    parts: list[tuple[np.ndarray, ...]] = []
    for no, meta in enumerate(layer.tiles):
        z = int(meta.zone[:-1])
        west, east = -180 + 6 * (z - 1), -180 + 6 * z
        w, _, e, _ = meta.wgs84_bounds()
        if west <= w and e <= east:
            continue
        edge_tiles += 1
        valid = np.flatnonzero(~masked_rows(layer.vectors(no)))
        x, y = meta.cell_xy(valid)
        lon, lat = Transformer.from_crs(meta.epsg, 4326, always_xy=True).transform(x, y)
        out = outside_zone_band(meta.zone, lon)
        if not out.any():
            continue
        tiles_out += 1
        beyond_deg = np.abs(lon[out] - np.where(lon[out] < west, west, east))
        beyond_m = beyond_deg * 111_320 * np.cos(np.radians(lat[out]))  # along the parallel; < 1 % error at < 2 km
        parts.append((np.full(int(out.sum()), no), valid[out], lat[out], lon[out], beyond_m))
    res: dict = {"outside_band": 0, "tiles_crossing_band_edge": edge_tiles, "tiles_with_outside_cells": tiles_out}
    if not parts:
        return res
    tile_no, offset, lat, lon, beyond = (np.concatenate(c) for c in zip(*parts, strict=True))
    res["outside_band"] = len(tile_no)
    res["beyond_edge_m"] = {
        k: round(float(v), 1)
        for k, v in zip(("p50", "p90", "p99", "max"), np.percentile(beyond, [50, 90, 99, 100]), strict=True)
    }
    pick = np.random.default_rng(seed).choice(len(tile_no), size=min(sample, len(tile_no)), replace=False)
    dup, missing, cos = 0, 0, []
    for i in pick:
        try:
            other = layer.locate(float(lat[i]), float(lon[i]))
        except ValueError:  # the containing zone's tile is not in this layer (outside the selection)
            missing += 1
            continue
        t2, o2 = (int(v[0]) for v in split_ids(np.array([other])))
        v2 = layer.vectors(t2)[o2]
        if v2[0] == MASKED:
            continue
        dup += 1
        a = dequantise_rows(layer.vectors(int(tile_no[i]))[int(offset[i])][None])[0]
        cos.append(float(a @ dequantise_rows(v2[None])[0]))
    res["sample"] = {"n": len(pick), "duplicated_in_correct_zone": dup, "no_tile_in_correct_zone": missing}
    if cos:
        res["sample"] |= {
            "cosine_p10": round(float(np.percentile(cos, 10)), 4),
            "cosine_p50": round(float(np.median(cos)), 4),
            "cosine_min": round(min(cos), 4),
        }
    return res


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
    p.add_argument("--overlap-sample", type=int, default=2000, help="out-of-band cells checked for a duplicate")
    p.add_argument("--seeds", type=Path, help="also check the cell under every seed (lat/lon -> cell, south-up tiles)")
    args = p.parse_args()
    layer_dir = args.data_dir / "layers" / str(args.year) / f"l{args.level}"
    params = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    run_id, run_dir = runinfo.start(params, args.data_dir, "verify")
    t0 = time.time()
    res = {"run_id": run_id, "layer": str(layer_dir), "totals": layer_totals(layer_dir)}
    t1 = time.time()
    points = (
        [(s["seed_id"], s["lat"], s["lon"]) for s in json.loads(args.seeds.read_text())["seeds"]] if args.seeds else []
    )
    res["spot_check"] = spot_check(layer_dir, args.spot, args.seed, points)
    res["spot_check_all_match"] = all(r["match"] for r in res["spot_check"])
    t2 = time.time()
    res["zone_overlap"] = zone_overlap(layer_dir, args.overlap_sample, args.seed)
    t3 = time.time()
    res["manifest"] = str(write_manifest(layer_dir))
    (run_dir / "verify.json").write_text(json.dumps(res, indent=1))
    runinfo.finish(
        run_dir, {"totals_s": round(t1 - t0, 1), "spot_s": round(t2 - t1, 1), "overlap_s": round(t3 - t2, 1)}
    )
    print(json.dumps({k: res[k] for k in ("run_id", "totals", "spot_check_all_match", "zone_overlap")}))


if __name__ == "__main__":
    main()
