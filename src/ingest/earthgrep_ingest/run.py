"""Read AEF tiles at the requested levels and write them in the layer format of earthgrep.layers."""

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
from pyproj import CRS
from rasterio.errors import RasterioIOError
from shapely.geometry.base import BaseGeometry

from earthgrep.aef import RawLayer, read_level
from earthgrep.layers import TileMeta, is_complete, masked_rows, write_tile
from earthgrep.regions import BBox, TileRef, conus_land, tiles_in, tiles_in_shape
from earthgrep.runlog import get_logger

log = get_logger("ingest")

TileJob = TileRef  # one tile to fetch: id, UTM zone, HTTPS URL


def select_tiles(cache_dir: Path, year: int, bbox: BBox, source: str = "sourcecoop") -> list[TileJob]:
    return tiles_in(cache_dir, year, bbox, source)


def select_shape_tiles(cache_dir: Path, year: int, shape: BaseGeometry, source: str = "sourcecoop") -> list[TileJob]:
    """Tiles whose footprint touches an outline, e.g. the union of some states (--states)."""
    return tiles_in_shape(cache_dir, year, shape, source)


def select_land_tiles(cache_dir: Path, year: int, source: str = "sourcecoop") -> list[TileJob]:
    """Tiles touching US land in the CONUS box (1,532 in 2024), as in test 6 and pca_spectrum.py."""
    return tiles_in_shape(cache_dir, year, conus_land(cache_dir), source)


def read_level_retrying(url: str, level_m: int, tries: int = 4) -> RawLayer:
    """read_level with bounded retries for transient HTTP errors (GDAL raises RasterioIOError for those).
    Every retry is logged; the last error is raised."""
    for attempt in range(1, tries + 1):
        try:
            return read_level(url, level_m)
        except RasterioIOError as e:
            if attempt == tries:
                raise
            log.warning("read retry", extra={"url": url, "level_m": level_m, "attempt": attempt, "error": repr(e)})
            time.sleep(5 * attempt)
    raise AssertionError("unreachable")


def ingest_tile(job: TileJob, year: int, level_m: int, layer_dir: Path) -> TileMeta:
    raw = read_level_retrying(job.url, level_m)
    data = np.moveaxis(raw.data, 0, -1)  # (64, H, W) -> (H, W, 64)
    epsg = CRS.from_string(raw.crs).to_epsg()
    if epsg is None:
        raise ValueError(f"{job.url}: CRS {raw.crs} has no EPSG code")
    meta = TileMeta(
        tile_id=job.tile_id,
        year=year,
        level_m=level_m,
        epsg=epsg,
        zone=job.zone,
        transform=tuple(raw.transform)[:6],
        height=data.shape[0],
        width=data.shape[1],
        valid_cells=int((~masked_rows(data.reshape(-1, data.shape[2]))).sum()),
        source_url=job.url,
    )
    meta.cell_ids()  # fails early if the tile is not aligned with our grid (docs/decisions.md D6)
    write_tile(layer_dir, meta, data)
    return meta


def ingest(
    jobs: list[TileJob],
    year: int,
    levels: list[int],
    layer_dir_for: Callable[[int, int], Path],
    workers: int = 4,
    overwrite: bool = False,
) -> dict[str, int]:
    """Ingest every (tile, level) not yet on disk. Returns counts; failures are logged and counted, not raised,
    so a long run survives a flaky read and can simply be re-run (completed tiles are skipped)."""
    todo = [
        (job, lv)
        for job in jobs
        for lv in levels
        if overwrite or not is_complete(layer_dir_for(year, lv), job.zone, job.tile_id)
    ]
    stats = {
        "tiles": len(jobs),
        "todo": len(todo),
        "done": 0,
        "failed": 0,
        "skipped": len(jobs) * len(levels) - len(todo),
    }
    log.info("plan", extra=stats | {"year": year, "levels": levels, "workers": workers})
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(ingest_tile, job, year, lv, layer_dir_for(year, lv)): (job, lv) for job, lv in todo}
        for fut in as_completed(futures):
            job, lv = futures[fut]
            try:
                meta = fut.result()
                stats["done"] += 1
                if stats["done"] % 25 == 0 or stats["done"] == len(todo):
                    elapsed = time.time() - t0
                    log.info(
                        "progress",
                        extra={
                            "done": stats["done"],
                            "of": len(todo),
                            "seconds": round(elapsed, 1),
                            "last": meta.tile_id,
                        },
                    )
            except Exception as e:
                stats["failed"] += 1
                log.error("tile failed", extra={"tile": job.tile_id, "level_m": lv, "error": repr(e)})
    log.info("finished", extra=stats | {"seconds": round(time.time() - t0, 1)})
    return stats
