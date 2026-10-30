"""Development truth for change queries: Annual NLCD land cover per 40 m New England cell and year, 2017-2025.
Tasks T5 "areas that became developed since 2017" and T6 "farmland lost to development since 2022" (plan §6.7).

    uv run python -m multiyear_ne.nlcd fetch     # 9 CONUS land cover GeoTIFFs (1.4 GB each) -> $EG_LABELS/nlcd/
    uv run python -m multiyear_ne.nlcd truth     # -> $EG_WORK/nlcd/<REGION>.npz, summary JSON
    uv run python -m multiyear_ne.nlcd seeds --concept developed   # or farmland -> $EG_WORK/nlcd/seeds-*.parquet

Annual NLCD Collection 1.2 Land Cover (USGS, June 2026, doi:10.5066/P94UXNTS), files
Annual_NLCD_LndCov_<year>_CU_C1V2.tif. USGS's requester-pays bucket s3://usgs-landcover/annual-nlcd/c1/v2/cu/mosaic/
holds them; the VM's role cannot read other accounts' buckets, so 2017-2025 were copied server-side (same region) to
$NLCD_S3 with Anthony's login on 28 Oct 2026 (`aws s3 cp --request-payer requester ...`). ScienceBase serves the same
data as zips behind a JavaScript download page. From the metadata (Annual_NLCD_LndCov_2025_CU_C1V2.xml, read 28 Oct
2026): 30 m, Albers equal area on WGS84, 105,000 x 160,000 pixels;
classes 11 water, 12 ice/snow, 21 developed open space, 22/23/24 developed low/medium/high intensity (impervious
20-49 / 50-79 / 80-100 %), 31 barren, 41/42/43 forest, 52 shrub, 71 grassland, 81 pasture/hay, 82 cultivated crops,
90/95 wetlands, 250 no data. The CRS and grid are read from each file, not assumed. Public domain (USGS).

Per 40 m cell and year the class is the majority of five samples (centre and 10 m in from each corner, as in
multiyear_ne.forest); a tie goes to the centre's class. Rules [decision, this experiment]:
- developed = 22, 23, 24. Class 21 (lawns, parks, < 20 % impervious) is neither developed nor undeveloped.
- T5, A = 2017, B = 2025: **new** = not developed and not 21 in 2017, first developed in a year y with A < y < B,
  and developed in every year from y to 2025; **stable** = developed in every year 2017-2025; **never** = neither
  developed nor 21 in any year. Others are don't-care.
- T6, A = 2022, B = 2025: **new** = 81 or 82 in 2021 and 2022, first developed in y with A < y < B, developed from y
  to 2025; **stable farm** = 81 or 82 in every year 2021-2025; **stable** developed as in T5.

Seeds (held out, NY/NJ/PA, like the solar and forest seeds): OSM polygons of 2-50 ha, `landuse` = residential,
commercial, industrial or retail for **developed**, farmland or meadow for **farmland**, from the shared PostGIS
database ($OSM_DSN). A polygon is kept when, in every year 2017-2025, at least SEED_SHARE of its cells have the
concept's NLCD classes (developed 22-24; farmland 81-82). OSM data (c) OpenStreetMap contributors (ODbL).
"""

import argparse
import json
import os
import subprocess

import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.windows import Window

from earthgrep.runlog import get_logger, run
from multiyear_ne.forest import CHUNK, OFFSETS, osm_polygons, polygon_cells, zones
from multiyear_ne.layers import NE, WORK, YEARS, Shard
from multiyear_ne.truth import LABELS

log = get_logger("multiyear-ne")
NLCD_S3 = os.environ.get("NLCD_S3", "s3://earthgrep-data-094028239533-usw2/research/anthony/nlcd/")
NAME = "Annual_NLCD_LndCov_{year}_CU_C1V2"
NLCD = LABELS / "nlcd"
OUT = WORK / "nlcd"
DEVELOPED = (22, 23, 24)
OPEN_SPACE = 21
FARM = (81, 82)
SEED_TAGS = {
    "developed": [f'{{"landuse": "{v}"}}' for v in ("residential", "commercial", "industrial", "retail")],
    "farmland": [f'{{"landuse": "{v}"}}' for v in ("farmland", "meadow")],
}
SEED_CLASSES = {"developed": DEVELOPED, "farmland": FARM}
SEED_SHARE = {"developed": 0.6, "farmland": 0.8}


def fetch() -> None:
    NLCD.mkdir(parents=True, exist_ok=True)
    for year in YEARS:
        name = f"{NAME.format(year=year)}.tif"
        if not (NLCD / name).exists():
            subprocess.run(["aws", "s3", "cp", "--only-show-errors", NLCD_S3 + name, str(NLCD / name)], check=True)
        log.info("nlcd tif", extra={"file": name, "bytes": (NLCD / name).stat().st_size})


def tif(year: int) -> str:
    got = sorted(NLCD.rglob(f"{NAME.format(year=year)}*.tif"))
    if len(got) != 1:
        raise SystemExit(f"expected one land cover tif for {year} under {NLCD}, found {got}")
    return str(got[0])


def mode5(s: np.ndarray) -> np.ndarray:
    """Majority of the five samples per row; a tie goes to sample 0 (the centre)."""
    best, cls = (s == s[:, :1]).sum(axis=1), s[:, 0].copy()
    for k in range(1, s.shape[1]):
        c = (s == s[:, k : k + 1]).sum(axis=1)
        better = c > best
        best[better], cls[better] = c[better], s[better, k]
    return cls


def cell_classes(ids: np.ndarray) -> np.ndarray:
    """Land cover class per cell and year of YEARS, uint8 [n, len(YEARS)]."""
    n = len(ids)
    with rasterio.open(tif(YEARS[0])) as src:
        crs, transform, shape = src.crs, src.transform, src.shape
    # sample points as row/col of the NLCD grid (the same grid every year, checked below)
    rows = np.empty((n, len(OFFSETS)), np.int32)
    cols = np.empty((n, len(OFFSETS)), np.int32)
    for pos, epsg, x, y in zones(ids):
        to_nlcd = Transformer.from_crs(epsg, crs, always_xy=True)
        for i in range(0, len(pos), CHUNK):
            p = pos[i : i + CHUNK]
            for k, (dx, dy) in enumerate(OFFSETS):
                ax, ay = to_nlcd.transform(x[i : i + CHUNK] + dx, y[i : i + CHUNK] + dy)
                cols[p, k] = np.floor((np.asarray(ax) - transform.c) / transform.a)
                rows[p, k] = np.floor((np.asarray(ay) - transform.f) / transform.e)
    r0, c0 = max(int(rows.min()), 0), max(int(cols.min()), 0)
    r1, c1 = min(int(rows.max()) + 1, shape[0]), min(int(cols.max()) + 1, shape[1])
    inside = (rows >= r0) & (rows < r1) & (cols >= c0) & (cols < c1)
    rows, cols = np.clip(rows, r0, r1 - 1) - r0, np.clip(cols, c0, c1 - 1) - c0
    out = np.empty((n, len(YEARS)), np.uint8)
    for j, year in enumerate(YEARS):
        with rasterio.open(tif(year)) as src:
            if src.crs != crs or src.transform != transform:
                raise SystemExit(f"{year}: NLCD grid differs from {YEARS[0]}")
            win = src.read(1, window=Window(c0, r0, c1 - c0, r1 - r0))
        s = np.where(inside, win[rows, cols], 250).astype(np.uint8)
        out[:, j] = mode5(s)
    return out


def developed(c: np.ndarray) -> np.ndarray:
    return np.isin(c, DEVELOPED)


def became_developed(cls: np.ndarray, a: int, b: int) -> tuple[np.ndarray, np.ndarray]:
    """(new, first year developed) for cells developed from some y with a < y < b through 2025, not developed in a."""
    ya = YEARS.index(a)
    dev = developed(cls)
    # first year from which the cell is developed in every later year (len(YEARS) if not developed in 2025)
    persists = np.flip(np.logical_and.accumulate(np.flip(dev, axis=1), axis=1), axis=1)
    first = np.where(persists.any(axis=1), persists.argmax(axis=1), len(YEARS))
    y = np.array([*YEARS, 9999])[first]
    return (~dev[:, ya]) & (y > a) & (y < b), y


def tasks(cls: np.ndarray) -> dict[str, np.ndarray]:
    dev = developed(cls)
    new5, _ = became_developed(cls, 2017, 2025)
    i21 = YEARS.index(2021)
    farm = np.isin(cls, FARM)
    new6, _ = became_developed(cls, 2022, 2025)
    return {
        "t5_new": new5 & (cls[:, 0] != OPEN_SPACE),
        "t5_stable": dev.all(axis=1),
        "t5_never": ~(dev | (cls == OPEN_SPACE)).any(axis=1),
        "t6_new": new6 & farm[:, i21] & farm[:, YEARS.index(2022)],
        "t6_stable_farm": farm[:, i21:].all(axis=1),
        "t6_stable": dev.all(axis=1),
    }


def truth() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with run() as run_id:
        summary: dict = {"run_id": run_id, "source": NLCD_S3, "years": list(YEARS), "regions": {}}
        for region in NE:
            ids = Shard(YEARS[-1], region).ids()
            ids.sort()
            cls = cell_classes(ids)
            np.savez(OUT / f"{region}.npz", ids=ids, cls=cls)
            t = tasks(cls)
            _, y5 = became_developed(cls, 2017, 2025)
            _, y6 = became_developed(cls, 2022, 2025)
            summary["regions"][region] = {
                "cells": len(ids),
                "developed_by_year": {str(y): int(developed(cls[:, j]).sum()) for j, y in enumerate(YEARS)},
                "farm_by_year": {str(y): int(np.isin(cls[:, j], FARM).sum()) for j, y in enumerate(YEARS)},
                "t5_new_by_year": {str(y): int((t["t5_new"] & (y5 == y)).sum()) for y in YEARS[1:-1]},
                "t6_new_by_year": {str(y): int((t["t6_new"] & (y6 == y)).sum()) for y in (2023, 2024)},
                **{k: int(v.sum()) for k, v in t.items()},
            }
            log.info("nlcd truth", extra={"region": region, **{k: int(v.sum()) for k, v in t.items()}})
        path = OUT / f"truth-{run_id}.json"
        path.write_text(json.dumps(summary, indent=1))
        print(path)


def seeds(concept: str, n: int, draw: int, tries: int = 400) -> None:
    g = osm_polygons(SEED_TAGS[concept])
    order = np.random.default_rng(draw).permutation(len(g))[:tries]
    cells = [polygon_cells(g.geometry.iloc[i]) for i in order]
    cls = cell_classes(np.concatenate(cells))
    keep, kept_cells, start = [], [], 0
    for i, c in zip(order, cells, strict=True):
        share = np.isin(cls[start : start + len(c)], SEED_CLASSES[concept]).mean(axis=0)  # per year
        start += len(c)
        if share.min() >= SEED_SHARE[concept]:
            keep.append(i)
            kept_cells.append(c)
            if len(keep) == n:
                break
    if not keep:
        raise SystemExit(f"no {concept} seed among {len(order)} OSM polygons passes the NLCD check")
    s = g.iloc[keep].reset_index(drop=True)
    s["cells"] = [c.tolist() for c in kept_cells]
    s["draw"] = draw
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"seeds-{concept}-draw{draw}.parquet"
    s.to_parquet(path)
    log.info(
        "nlcd seeds",
        extra={
            "concept": concept,
            "candidates": len(g),
            "tried": len(order),
            "kept": len(s),
            "by_region": s["region"].value_counts().to_dict(),
        },
    )
    print(path)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("step", choices=["fetch", "truth", "seeds"])
    p.add_argument("--concept", choices=sorted(SEED_TAGS), default="developed", help="seeds: which concept")
    p.add_argument("--n", type=int, default=30, help="seeds: how many")
    p.add_argument("--draw", type=int, default=0, help="seeds: random draw")
    args = p.parse_args()
    if args.step == "fetch":
        fetch()
    elif args.step == "truth":
        truth()
    else:
        seeds(args.concept, args.n, args.draw)


if __name__ == "__main__":
    main()
