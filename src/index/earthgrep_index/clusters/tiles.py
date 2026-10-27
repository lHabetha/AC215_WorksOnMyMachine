"""Pass 1 of the cluster-index build, per AEF tile and resumable through done-markers in the store.

extract: read the tile's overview level (earthgrep_ingest.run.read_level_retrying, the ingest code path), drop masked
  cells (-128), drop cells whose centre lies outside their UTM zone's 6-degree longitude band (D14: the neighbouring
  zone's tile holds that ground) or beyond the equator (the other hemisphere's tile holds it), label each cell with
  its region (regionmap.rasterize_regions), and write a chunk sorted by region: vec.npy int8 [n, 64], ids.npy uint64
  [n] (D6 cell ids), reg.npy uint16 [n], plus sample.npy, a Bernoulli sample of the kept cells (int8) for k-means.
  done.json (region row ranges, counts) is written last.
assign: nearest centroid of every kept cell (exact inner product, FAISS flat) -> clu.npy uint16 [n], then clu.json.

Chunks are written to a local scratch directory and copied to the store, so a preempted VM (blank local SSD)
re-downloads finished chunks instead of re-reading the COGs.
"""

import json
import os
import time
import zlib
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from multiprocessing import get_context
from pathlib import Path
from typing import Any

import numpy as np

from earthgrep.aef import DIM, MASKED
from earthgrep.grid import in_hemisphere, tile_cell_ids, zone_from_epsg
from earthgrep.runlog import get_logger
from earthgrep_index.clusters.store import Store

log = get_logger("index.clusters")

CHUNK_FILES = ("vec", "ids", "reg", "sample")


@dataclass(frozen=True)
class TileJob:
    tile_id: str
    zone: str
    url: str


@dataclass(frozen=True)
class BuildPaths:
    store_url: str
    build_id: str
    scratch: str

    @property
    def store(self) -> Store:
        return Store(self.store_url)

    def tile_rel(self, tile_id: str, name: str) -> str:
        return f"tmp-build/{self.build_id}/tiles/{tile_id}/{name}"

    def tile_local(self, tile_id: str, name: str) -> Path:
        return Path(self.scratch) / self.build_id / "tiles" / tile_id / name


def in_zone_band(epsg: int, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """True where the UTM point lies inside its zone's longitude band [-180 + 6(z-1), -180 + 6z)."""
    from pyproj import Transformer

    zone, _ = zone_from_epsg(epsg)
    lon, _ = Transformer.from_crs(epsg, 4326, always_xy=True).transform(xs, ys)
    west = -180.0 + 6 * (zone - 1)
    return (lon >= west) & (lon < west + 6)


_STATES: Any = None


def _states(cache_dir: str) -> Any:
    global _STATES
    if _STATES is None:
        from earthgrep_index.clusters.regionmap import REGIONS_FILE_ENV, load_regions

        _STATES, _ = load_regions(Path(cache_dir), os.environ.get(REGIONS_FILE_ENV))
    return _STATES


def extract_tile(job: TileJob, level_m: int, paths: BuildPaths, cache_dir: str, sample_frac: float, seed: int) -> dict:
    """Pass 1a for one tile. Returns the done.json record."""
    from pyproj import CRS

    from earthgrep_index.clusters.regionmap import DROP_NONE_ENV, rasterize_regions
    from earthgrep_ingest.run import read_level_retrying

    t0 = time.time()
    raw = read_level_retrying(job.url, level_m)
    t_read = time.time() - t0
    epsg = CRS.from_string(raw.crs).to_epsg()
    if epsg is None:
        raise ValueError(f"{job.url}: CRS {raw.crs} has no EPSG code")
    _, h, w = raw.data.shape
    tf = tuple(raw.transform)[:6]
    vec = raw.data.reshape(DIM, -1).T  # (h*w, 64) view, row-major over the stored (south-up) array
    valid = vec[:, 0] != MASKED
    n_valid = int(valid.sum())
    idx = np.flatnonzero(valid)
    r, c = np.divmod(idx, w)
    a, _, x0, _, e, y0 = tf
    ys = y0 + (r + 0.5) * e
    band = in_zone_band(epsg, x0 + (c + 0.5) * a, ys) & in_hemisphere(epsg, ys)
    idx = idx[band]
    reg = rasterize_regions(_states(cache_dir), epsg, tf, h, w).ravel()[idx]
    if os.environ.get(DROP_NONE_ENV) == "1":  # --regions served: no cluster or shard work for unserved cells
        keep = reg > 0
        idx, reg = idx[keep], reg[keep]
    order = np.argsort(reg, kind="stable")
    idx, reg = idx[order], reg[order]
    ids = tile_cell_ids(epsg, level_m, tf, h, w, strict=False)[idx].astype(np.uint64)
    v = np.ascontiguousarray(vec[idx])
    rng = np.random.default_rng([seed, zlib.crc32(job.tile_id.encode())])
    sample = v[rng.random(len(v)) < sample_frac]
    counts = np.bincount(reg, minlength=1)
    starts = np.concatenate([[0], np.cumsum(counts)])
    ranges = {int(g): [int(starts[g]), int(starts[g + 1])] for g in np.flatnonzero(counts)}
    for name, arr in (("vec", v), ("ids", ids), ("reg", reg), ("sample", sample)):
        p = paths.tile_local(job.tile_id, f"{name}.npy")
        p.parent.mkdir(parents=True, exist_ok=True)
        np.save(p, arr)
        paths.store.put(p, paths.tile_rel(job.tile_id, f"{name}.npy"))
    rec = {
        "tile_id": job.tile_id,
        "zone": job.zone,
        "epsg": epsg,
        "url": job.url,
        "transform": list(tf),
        "height": h,
        "width": w,
        "cells": h * w,
        "valid": n_valid,
        "out_of_band": n_valid - len(idx),
        "kept": len(idx),
        "sampled": len(sample),
        "region_ranges": ranges,
        "read_s": round(t_read, 2),
        "total_s": round(time.time() - t0, 2),
    }
    p = paths.tile_local(job.tile_id, "done.json")
    p.write_text(json.dumps(rec))
    paths.store.put(p, paths.tile_rel(job.tile_id, "done.json"))
    return rec


def _init_worker() -> None:
    os.environ.setdefault("OMP_NUM_THREADS", "1")


def extract_all(
    jobs: list[TileJob], level_m: int, paths: BuildPaths, cache_dir: str, sample_frac: float, seed: int, workers: int
) -> list[dict]:
    """Pass 1a over all tiles in a process pool; tiles with a done.json in the store are skipped. Returns every
    tile's record (finished earlier or now). Raises if any tile failed after retries (re-run to resume)."""
    store = paths.store
    done = {p.split("/")[-2] for p in store.glob(f"tmp-build/{paths.build_id}/tiles/*/done.json")}
    todo = [j for j in jobs if j.tile_id not in done]
    log.info("extract plan", extra={"tiles": len(jobs), "done": len(done), "todo": len(todo), "workers": workers})
    failed, t0, n = [], time.time(), 0
    if todo:
        ctx = get_context("spawn")
        with ProcessPoolExecutor(workers, mp_context=ctx, initializer=_init_worker) as pool:
            futs = {pool.submit(extract_tile, j, level_m, paths, cache_dir, sample_frac, seed): j for j in todo}
            for fut in as_completed(futs):
                try:
                    fut.result()
                    n += 1
                    if n % 50 == 0 or n == len(todo):
                        log.info("extract progress", extra={"done": n, "of": len(todo), "s": round(time.time() - t0)})
                except Exception as e:
                    failed.append(futs[fut].tile_id)
                    log.error("extract failed", extra={"tile": futs[fut].tile_id, "error": repr(e)})
    if failed:
        raise RuntimeError(f"{len(failed)} tiles failed: {failed[:10]} ... re-run to resume")
    return load_records(paths, [j.tile_id for j in jobs])


def load_records(paths: BuildPaths, tile_ids: list[str]) -> list[dict]:
    def one(t: str) -> dict:
        p = paths.tile_local(t, "done.json")
        if not p.exists():
            paths.store.get(paths.tile_rel(t, "done.json"), p)
        return json.loads(p.read_text())

    with ThreadPoolExecutor(32) as pool:
        return list(pool.map(one, tile_ids))


def fetch_chunks(paths: BuildPaths, tile_ids: list[str], names: tuple[str, ...], threads: int = 32) -> None:
    """Make sure the named chunk files exist on the local scratch (after a preemption they come from the store)."""

    def one(t: str) -> None:
        for name in names:
            p = paths.tile_local(t, f"{name}.npy")
            if not p.exists():
                paths.store.get(paths.tile_rel(t, f"{name}.npy"), p)

    with ThreadPoolExecutor(threads) as pool:
        list(pool.map(one, tile_ids))


def gather_sample(paths: BuildPaths, tile_ids: list[str], size: int, seed: int) -> np.ndarray:
    """Concatenate every tile's Bernoulli sample and draw exactly `size` rows uniformly (all rows if fewer)."""
    fetch_chunks(paths, tile_ids, ("sample",))
    parts = [np.load(paths.tile_local(t, "sample.npy")) for t in tile_ids]
    x = np.concatenate(parts) if parts else np.empty((0, DIM), np.int8)
    if len(x) > size:
        keep = np.sort(np.random.default_rng(seed).choice(len(x), size=size, replace=False))
        x = x[keep]
    return x


def assign_all(paths: BuildPaths, tile_ids: list[str], centroids: np.ndarray, threads: int, ef: int | None) -> dict:
    """Pass 1b: nearest centroid of every kept cell -> clu.npy uint16 per tile, resumable through clu.json.
    ef None = exact (FAISS IndexFlatIP), else HNSW with efSearch = ef (kmeans.centroid_index). Rows are de-quantised
    but not normalised: centroids are unit, so the argmax is the same."""
    import faiss

    from earthgrep_index.clusters.kmeans import centroid_index
    from earthgrep_index.layerview import dequantise_rows

    if len(centroids) > 1 << 16:
        raise ValueError("cluster ids are stored as uint16")
    faiss.omp_set_num_threads(threads)
    index = centroid_index(centroids, ef)
    store = paths.store
    done = {p.split("/")[-2] for p in store.glob(f"tmp-build/{paths.build_id}/tiles/*/clu.json")}
    todo = [t for t in tile_ids if t not in done]
    log.info("assign plan", extra={"tiles": len(tile_ids), "done": len(done), "todo": len(todo)})
    t0, cells, search_s = time.time(), 0, 0.0

    def load(t: str) -> tuple[str, np.ndarray]:
        p = paths.tile_local(t, "vec.npy")
        if not p.exists():
            store.get(paths.tile_rel(t, "vec.npy"), p)
        return t, dequantise_rows(np.load(p))

    def save(t: str, clu: np.ndarray) -> None:
        p = paths.tile_local(t, "clu.npy")
        np.save(p, clu)
        store.put(p, paths.tile_rel(t, "clu.npy"))
        j = paths.tile_local(t, "clu.json")
        j.write_text(json.dumps({"tile_id": t, "n": len(clu)}))
        store.put(j, paths.tile_rel(t, "clu.json"))

    with ThreadPoolExecutor(6) as readers, ThreadPoolExecutor(8) as writers:
        pending = [readers.submit(load, t) for t in todo[:6]]
        nxt, writes = 6, []
        for i in range(len(todo)):
            t, f = pending[i].result()
            pending[i] = None  # ty: ignore[invalid-assignment]  (free the floats once used)
            if nxt < len(todo):
                pending.append(readers.submit(load, todo[nxt]))
                nxt += 1
            t1 = time.time()
            if len(f):
                _, lab = index.search(f, 1)
                clu = lab[:, 0].astype(np.uint16)
            else:
                clu = np.empty(0, np.uint16)
            search_s += time.time() - t1
            cells += len(f)
            writes.append(writers.submit(save, t, clu))
            if (i + 1) % 50 == 0 or i + 1 == len(todo):
                log.info(
                    "assign progress",
                    extra={"done": i + 1, "of": len(todo), "cells": cells, "s": round(time.time() - t0)},
                )
        for w in writes:
            w.result()
    wall = time.time() - t0
    return {
        "tiles_now": len(todo),
        "cells_now": cells,
        "wall_s": round(wall, 1),
        "search_s": round(search_s, 1),
        "cells_per_s": round(cells / wall) if cells else None,
    }
