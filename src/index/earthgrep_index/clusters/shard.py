"""Pass 2: one cluster-ordered shard per region, and the reader for that format.

{REGION}.bin: for each cluster c = 0 .. k-1 in order, one contiguous block
    int8 vectors [n_c, 64] (source quantisation, unchanged), then uint64 cell ids [n_c] (D6 packing), little-endian.
{REGION}.offsets: uint64 [k, 2] little-endian, row c = (byte offset of cluster c's block in .bin, n_c).
    Cluster c's ids start at offset + 64 * n_c; empty clusters have n_c = 0 and the offset where they would start.
Inside a cluster, cells keep pass-1 order (tiles sorted by (zone, tile_id), then row-major within the tile).

A region is gathered from the per-tile chunks on the local scratch (each chunk is already sorted by region, so this
reads only that region's rows) and sorted by cluster in RAM: never the whole of CONUS at once (~450 GB). Regions run
in parallel under a memory budget.
"""

import hashlib
import json
import time
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from multiprocessing import get_context
from pathlib import Path

import numpy as np

from earthgrep.aef import DIM
from earthgrep.runlog import get_logger
from earthgrep_index.clusters.tiles import BuildPaths

log = get_logger("index.clusters")

ROW_BYTES = DIM + 8  # int8 vector + uint64 id
PEAK_BYTES_PER_CELL = 2 * ROW_BYTES + 2 * 8 + 4  # gathered + sorted copies, argsort, clusters


def shard_region(
    region: str, code: int, paths: BuildPaths, records: list[dict], k: int, out_rel: str, check_unique: bool = True
) -> dict:
    """Gather, sort and write one region; upload .bin and .offsets to out_rel/; return its manifest entry."""
    t0 = time.time()
    vecs, ids, clus = [], [], []
    for rec in records:
        rng = rec["region_ranges"].get(str(code))
        if not rng:
            continue
        s, e = rng
        t = rec["tile_id"]
        vecs.append(np.load(paths.tile_local(t, "vec.npy"), mmap_mode="r")[s:e])
        ids.append(np.load(paths.tile_local(t, "ids.npy"), mmap_mode="r")[s:e])
        clus.append(np.load(paths.tile_local(t, "clu.npy"), mmap_mode="r")[s:e])
    v = np.concatenate(vecs) if vecs else np.empty((0, DIM), np.int8)
    i = np.concatenate(ids) if ids else np.empty(0, np.uint64)
    c = np.concatenate(clus) if clus else np.empty(0, np.uint16)
    del vecs, ids, clus
    t_gather = time.time() - t0
    n = len(v)
    if check_unique and n and len(np.unique(i)) != n:
        raise ValueError(f"{region}: duplicate cell ids")
    order = np.argsort(c, kind="stable")
    counts = np.bincount(c, minlength=k).astype(np.uint64)
    if len(counts) != k:
        raise ValueError(f"{region}: cluster id >= k")
    v, i = v[order], i[order]
    del order, c
    t_sort = time.time() - t0 - t_gather
    starts = np.concatenate([[0], np.cumsum(counts)]).astype(np.int64)
    offsets = np.empty((k, 2), np.uint64)
    offsets[:, 0] = (starts[:-1] * ROW_BYTES).astype(np.uint64)
    offsets[:, 1] = counts
    local_dir = Path(paths.scratch) / paths.build_id / "out"
    local_dir.mkdir(parents=True, exist_ok=True)
    bin_path, off_path = local_dir / f"{region}.bin", local_dir / f"{region}.offsets"
    h = hashlib.sha256()
    with open(bin_path, "wb") as f:
        for cl in np.flatnonzero(counts):
            a, b = starts[cl], starts[cl + 1]
            for block in (v[a:b], i[a:b].astype("<u8", copy=False)):
                mv = memoryview(np.ascontiguousarray(block)).cast("B")
                h.update(mv)
                f.write(mv)
    off_bytes = offsets.astype("<u8").tobytes()
    off_path.write_bytes(off_bytes)
    size = bin_path.stat().st_size
    if size != n * ROW_BYTES:
        raise ValueError(f"{region}: wrote {size} bytes, expected {n * ROW_BYTES}")
    t_write = time.time() - t0 - t_gather - t_sort
    store = paths.store
    store.put(bin_path, f"{out_rel}/{region}.bin")
    store.put(off_path, f"{out_rel}/{region}.offsets")
    entry = {
        "region": region,
        "code": code,
        "cells": n,
        "bin_bytes": size,
        "offsets_bytes": len(off_bytes),
        "sha256_bin": h.hexdigest(),
        "sha256_offsets": hashlib.sha256(off_bytes).hexdigest(),
        "nonempty_clusters": int((counts > 0).sum()),
        "largest_cluster": int(counts.max()) if n else 0,
        "seconds": {
            "gather": round(t_gather, 1),
            "sort": round(t_sort, 1),
            "write": round(t_write, 1),
            "upload": round(time.time() - t0 - t_gather - t_sort - t_write, 1),
        },
    }
    store.write_json(f"tmp-build/{paths.build_id}/shards/{region}.json", entry)
    return entry


def shard_all(
    codes: list[str],
    wanted: list[str],
    paths: BuildPaths,
    records: list[dict],
    k: int,
    out_rel: str,
    workers: int,
    mem_budget_gb: float,
) -> dict[str, dict]:
    """Shard every wanted region (skipping those with a finished marker), largest first, at most `workers` at a time
    and within a memory budget (estimated peak per region)."""
    store = paths.store
    done = {Path(p).stem for p in store.glob(f"tmp-build/{paths.build_id}/shards/*.json")}
    sizes = {r: 0 for r in wanted}
    for rec in records:
        for g, (s, e) in rec["region_ranges"].items():
            r = codes[int(g)]
            if r in sizes:
                sizes[r] += e - s
    todo = sorted((r for r in wanted if r not in done), key=lambda r: -sizes[r])
    log.info("shard plan", extra={"regions": len(wanted), "done": len(done), "todo": len(todo)})
    budget = mem_budget_gb * 1e9
    ctx = get_context("spawn")
    running: dict = {}
    t0 = time.time()
    with ProcessPoolExecutor(workers, mp_context=ctx) as pool:
        while todo or running:
            used = sum(sizes[r] * PEAK_BYTES_PER_CELL for r in running.values())
            started = False
            for r in list(todo):
                need = sizes[r] * PEAK_BYTES_PER_CELL
                if len(running) < workers and (not running or used + need <= budget):
                    fut = pool.submit(shard_region, r, codes.index(r), paths, records, k, out_rel)
                    running[fut] = r
                    todo.remove(r)
                    used += need
                    started = True
            if not running:
                continue
            fin, _ = wait(list(running), return_when=FIRST_COMPLETED, timeout=None if not started else 0.1)
            for fut in fin:
                r = running.pop(fut)
                e = fut.result()  # a failure stops the step; re-run resumes
                log.info("shard done", extra={"region": r, "cells": e["cells"], "s": round(time.time() - t0)})
    return {r: store.read_json(f"tmp-build/{paths.build_id}/shards/{r}.json") for r in wanted}


class Shard:
    """Reader for one region's .bin/.offsets (memory-mapped)."""

    def __init__(self, bin_path: Path, offsets_path: Path) -> None:
        self.offsets = np.fromfile(offsets_path, dtype="<u8").reshape(-1, 2).astype(np.int64)
        self.raw = np.memmap(bin_path, dtype=np.uint8, mode="r")
        self.k = len(self.offsets)
        self.counts = self.offsets[:, 1]
        self.n = int(self.counts.sum())

    def cluster(self, c: int) -> tuple[np.ndarray, np.ndarray]:
        """(int8 vectors [n_c, 64], uint64 ids [n_c]) of cluster c."""
        off, n = int(self.offsets[c, 0]), int(self.offsets[c, 1])
        vec = self.raw[off : off + n * DIM].view(np.int8).reshape(n, DIM)
        ids = self.raw[off + n * DIM : off + n * ROW_BYTES].view("<u8")
        return vec, ids

    def check(self) -> None:
        """Offsets are contiguous, start at 0 and end at the file size."""
        ends = self.offsets[:, 0] + self.counts * ROW_BYTES
        if self.offsets[0, 0] != 0 or (self.offsets[1:, 0] != ends[:-1]).any() or ends[-1] != len(self.raw):
            raise ValueError("offsets do not tile the .bin file")


def write_manifest(store_rel: str, paths: BuildPaths, manifest: dict) -> None:
    paths.store.write_json(f"{store_rel}/manifest.json", manifest)
    log.info("manifest written", extra={"path": paths.store.uri(f"{store_rel}/manifest.json")})


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(1 << 24):
            h.update(b)
    return h.hexdigest()


def dumps(obj: object) -> str:
    return json.dumps(obj, indent=1)
