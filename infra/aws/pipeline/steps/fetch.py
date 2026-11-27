"""Step 1, GetData: pull the newest AEF year for the Netherlands at 40 m from the public Source Cooperative mirror.

Scope `americas-europe` (MS5, 27 Nov 2026) instead takes a random sample of `--tiles` AEF tiles from the two boxes
that hold the index's 581 regions (the Americas and Europe, SCOPES below) and keeps a random `--cell-frac` of each
tile's unmasked in-band 40 m cells: the same data the world index is trained on, at a size one job can hold.

1. Read the AEF tile index (every tile x every year) and pick the year: `--year`, or the newest year in the index
   when `--year 0` (the default), so a new AEF release is picked up without a code change.
2. Every tile of that year whose footprint touches the Netherlands outline (netherlands.geojson, Natural Earth).
3. Per tile: read the 40 m internal overview (1/4 of the 10 m grid, mean of the child vectors, re-normalised; see
   earthgrep.aef.read_level), keep cells whose centre is inside the Netherlands, not masked, and inside the tile's
   own UTM zone band (neighbouring zones overlap at 6 deg E; the world build drops the same "out of band" cells).
4. Shuffle with the seed, hold out `--holdout-frac` for the evaluation step, write train.npy, holdout.npy (int8
   [n, 64], the AEF encoding unchanged) and meta.json.

The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind. (CC-BY 4.0)
"""

from __future__ import annotations

import argparse
import json
import os
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from aefio import DIM, MASKED, log, write_json

INDEX_URL = "https://data.source.coop/tge-labs/aef/v1/annual/aef_index.parquet"
MIRROR = "s3://us-west-2.opendata.source.coop/"
# On AWS in us-west-2 the mirror's bucket itself is the fast, free way in (earthgrep.aef.SOURCECOOP_BASE).
MIRROR_HTTPS = os.environ.get("AEF_MIRROR_HTTPS", "https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop/")
GDAL_ENV = {
    "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
    "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tif,.tiff",
    "GDAL_HTTP_MULTIRANGE": "YES",
    "GDAL_HTTP_MERGE_CONSECUTIVE_RANGES": "YES",
    "GDAL_HTTP_MAX_RETRY": "5",
    "GDAL_HTTP_RETRY_DELAY": "2",
}
HERE = Path(__file__).resolve().parent
# west, south, east, north (WGS84): boxes around the index's regions (src/tools/earthgrep_tools/data/regions.geojson.gz:
# the Americas from Alaska to Tierra del Fuego, Europe from Iceland to Ukraine). Boxes, so the sample also holds some
# tiles outside the regions (Greenland's edge, the Balkans): fine for a training sample.
SCOPES = {"americas-europe": [(-170.0, -56.0, -34.0, 72.0), (-25.0, 35.0, 41.0, 71.5)]}


def outline() -> dict:
    """The Netherlands (European part) as one GeoJSON geometry in WGS84."""
    return json.loads((HERE / "netherlands.geojson").read_text())["features"][0]["geometry"]


def bounds(geom: dict) -> tuple[float, float, float, float]:
    pts = np.array([p for poly in geom["coordinates"] for ring in poly for p in ring])
    return float(pts[:, 0].min()), float(pts[:, 1].min()), float(pts[:, 0].max()), float(pts[:, 1].max())


def load_index(path: Path) -> dict[str, np.ndarray]:
    import pyarrow.parquet as pq

    if not path.exists():
        urllib.request.urlretrieve(INDEX_URL, path)
    cols = ["path", "year", "utm_zone", "wgs84_west", "wgs84_south", "wgs84_east", "wgs84_north"]
    t = pq.read_table(path, columns=cols)
    return {c: t.column(c).to_numpy(zero_copy_only=False) for c in cols}


def select_tiles(idx: dict[str, np.ndarray], year: int, box: tuple[float, float, float, float]) -> list[dict]:
    w, s, e, n = box
    hit = (
        (idx["year"] == year)
        & (idx["wgs84_east"] > w)
        & (idx["wgs84_west"] < e)
        & (idx["wgs84_north"] > s)
        & (idx["wgs84_south"] < n)
    )
    return [
        {"path": str(p), "url": MIRROR_HTTPS + str(p)[len(MIRROR) :], "zone": str(z)}
        for p, z in zip(idx["path"][hit], idx["utm_zone"][hit])
    ]


def select_scope_tiles(idx: dict[str, np.ndarray], year: int, scope: str, n: int, seed: int) -> tuple[list[dict], int]:
    """A random sample of n tiles of the year inside the scope's boxes, and how many there were to choose from."""
    seen: dict[str, dict] = {}
    for box in SCOPES[scope]:
        for t in select_tiles(idx, year, box):
            seen[t["path"]] = t
    paths = sorted(seen)
    pick = np.random.default_rng(seed).choice(len(paths), min(n, len(paths)), replace=False)
    return [seen[paths[i]] for i in sorted(pick)], len(paths)


def zone_band(zone: str) -> tuple[float, float]:
    """Longitude band of a UTM zone such as '31N'."""
    west = -180.0 + 6.0 * (int(zone[:-1]) - 1)
    return west, west + 6.0


def read_tile(tile: dict, geom: dict | None, level_m: int, frac: float = 1.0, seed: int = 0) -> np.ndarray:
    """Kept 40 m cells of one tile as int8 [n, 64]: inside geom (None = the whole tile), unmasked, in the tile's UTM
    band, then a random `frac` of them."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.features import geometry_mask
    from rasterio.warp import transform, transform_geom

    f = level_m // 10
    t0 = time.time()
    with rasterio.Env(**GDAL_ENV), rasterio.open(tile["url"]) as src:
        h, w = src.height // f, src.width // f
        # out_shape equal to an overview's size makes GDAL read that overview (earthgrep.aef.read_level)
        arr = src.read(out_shape=(src.count, h, w), resampling=Resampling.nearest)
        tf = src.transform * src.transform.scale(src.width / w, src.height / h)
        crs = src.crs
    if arr.shape[0] != DIM:
        raise ValueError(f"{tile['path']}: {arr.shape[0]} channels, expected {DIM}")
    inside = arr[0] != MASKED  # masked = all channels -128 (README)
    if geom is not None:
        inside &= geometry_mask([transform_geom("EPSG:4326", crs, geom)], out_shape=(h, w), transform=tf, invert=True)
    rows, cols = np.nonzero(inside)
    if len(rows):
        xs = tf.c + (cols + 0.5) * tf.a + (rows + 0.5) * tf.b  # cell centres in the tile's CRS (affine transform)
        ys = tf.f + (cols + 0.5) * tf.d + (rows + 0.5) * tf.e
        lon = np.asarray(transform(crs, "EPSG:4326", xs, ys)[0])
        lo, hi = zone_band(tile["zone"])
        band = (lon >= lo) & (lon < hi)
        rows, cols = rows[band], cols[band]
    if frac < 1.0 and len(rows):
        keep = np.random.default_rng(seed).random(len(rows)) < frac
        rows, cols = rows[keep], cols[keep]
    vec = np.ascontiguousarray(arr[:, rows, cols].T)
    log("tile", path=tile["path"], cells=len(vec), seconds=round(time.time() - t0, 1))
    return vec


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--year", type=int, default=0, help="0 = the newest year in the AEF index")
    p.add_argument("--level", type=int, default=40, help="cell size in metres (an AEF overview level)")
    p.add_argument("--holdout-frac", type=float, default=0.05)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--max-tiles", type=int, default=0, help="tests only: read at most this many tiles")
    p.add_argument("--scope", default="nl", choices=["nl", *SCOPES], help="nl, or a sample of a larger area")
    p.add_argument("--tiles", type=int, default=300, help="scope sample: number of random tiles")
    p.add_argument("--cell-frac", type=float, default=0.03, help="scope sample: share of each tile's cells kept")
    p.add_argument("--work", type=Path, default=Path("/tmp/aef"))
    p.add_argument("--out", type=Path, default=Path("/opt/ml/processing/output/data"))
    a = p.parse_args(argv)
    t0 = time.time()
    a.work.mkdir(parents=True, exist_ok=True)
    geom = outline() if a.scope == "nl" else None
    idx = load_index(a.work / "aef_index.parquet")
    years = sorted({int(y) for y in idx["year"]})
    year = a.year or years[-1]
    if year not in years:
        raise SystemExit(f"year {year} is not in the AEF index (has {years[0]}-{years[-1]})")
    if geom is not None:
        tiles, candidates, frac = select_tiles(idx, year, bounds(geom)), None, 1.0
    else:
        (tiles, candidates), frac = select_scope_tiles(idx, year, a.scope, a.tiles, a.seed), a.cell_frac
    if a.max_tiles:
        tiles = tiles[: a.max_tiles]
    log("selected", year=year, newest=years[-1], scope=a.scope, tiles=len(tiles), candidates=candidates)
    with ThreadPoolExecutor(a.workers) as pool:
        parts = list(pool.map(lambda it: read_tile(it[1], geom, a.level, frac, a.seed + it[0]), enumerate(tiles)))
    vec = np.concatenate(parts) if parts else np.empty((0, DIM), np.int8)
    rng = np.random.default_rng(a.seed)
    vec = vec[rng.permutation(len(vec))]
    n_hold = round(len(vec) * a.holdout_frac)
    a.out.mkdir(parents=True, exist_ok=True)
    np.save(a.out / "holdout.npy", vec[:n_hold])
    np.save(a.out / "train.npy", vec[n_hold:])
    meta = {
        "region": "NL" if a.scope == "nl" else f"{a.scope}-sample",
        "scope": a.scope,
        "tiles_selected": len(tiles),
        "tiles_with_cells": sum(len(v) > 0 for v in parts),
        "tile_candidates": candidates,
        "cell_frac": frac,
        "year": year,
        "newest_year_in_index": years[-1],
        "level_m": a.level,
        "cells": len(vec),
        "train_cells": len(vec) - n_hold,
        "holdout_cells": n_hold,
        "seed": a.seed,
        "tiles": [{"path": t["path"], "zone": t["zone"], "cells": len(v)} for t, v in zip(tiles, parts)],
        "source": INDEX_URL,
        "outline": "netherlands.geojson (Natural Earth 1:50m, public domain)" if geom else f"boxes {SCOPES[a.scope]}",
        "seconds": round(time.time() - t0, 1),
        "attribution": "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google "
        "DeepMind. (CC-BY 4.0)",
    }
    write_json(a.out / "meta.json", meta)
    log("done", **{k: v for k, v in meta.items() if k != "tiles"})


if __name__ == "__main__":
    main()
