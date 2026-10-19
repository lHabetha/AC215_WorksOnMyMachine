"""Step 3b (and 5/6): assign every valid 10 m cell of the subset to its nearest centroid through HNSW.

    python -m c10.assign --label k65536 --centroids DIR/centroids-k65536.npy

efSearch: the smallest of EFS whose top-1 agreement with brute force on 1M random subset cells is >= MIN_AGREEMENT
(all measured values are recorded). Per tile (subset order = LayerView order, i.e. internal tile numbers):
DATA/work/valid/{t:04d}.npy (uint32 row-major offsets of the valid cells, shared by every k) and
DATA/work/assign-{label}/a-{t:04d}.npy (uint32 cluster of each valid cell). For the bucket, a full-grid copy per tile
(uint32 (8192*8192,), row-major as stored = south-up rows, 0xFFFFFFFF = masked) as compressed .npz plus
manifest.json (tile id, zone, EPSG, affine transform, size). Timing: read = copying the int8 rows from the SSD,
decode = de-quantisation + normalisation, assign = HNSW search (wall seconds of each part; read and decode run in
DECODE_THREADS threads ahead of the search).
"""

import argparse
import json
import os
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import faiss
import numpy as np

from c10.common import DATA, log, upload, write_json
from c10.train import hnsw

EFS = (16, 24, 32, 48, 64)
MIN_AGREEMENT = 0.999
CHUNK = 1 << 22
DECODE_THREADS = 8
MASKED = -128
NONE = np.uint32(0xFFFFFFFF)


def layer_and_subset() -> tuple:
    from earthgrep_index.layerview import LayerView

    plan = json.loads((DATA / "subset.json").read_text())
    return LayerView(Path("/mnt/data/layers/2024/l10"), plan["tiles"]), plan


def unit(block: np.ndarray) -> np.ndarray:
    f = block.astype(np.float32)
    f = (f / 127.5) ** 2 * np.sign(f)
    return f / np.linalg.norm(f, axis=1, keepdims=True)


def random_cells(layer, n: int, seed: int) -> np.ndarray:
    """n valid cells drawn uniformly over the subset (rows read from the SSD), as unit float32."""
    rng = np.random.default_rng(seed)
    sizes = np.array([t.valid_cells for t in layer.tiles], np.float64)
    per = rng.multinomial(n, sizes / sizes.sum())
    out = []
    for t, m in enumerate(per):
        if m == 0:
            continue
        vec, meta = layer.vectors(t), layer.tiles[t]
        share = meta.valid_cells / meta.n_cells
        # random rows only (reading channel 0 of whole tiles would touch every page of the subset)
        r = np.unique(rng.integers(meta.n_cells, size=int(m / share * 1.5) + 1000))
        rows = np.asarray(vec[r])
        rows = rows[rows[:, 0] != MASKED]
        out.append(unit(rows[rng.permutation(len(rows))[: int(m)]]))
    return np.concatenate(out)


def choose_ef(cents: np.ndarray, x: np.ndarray) -> tuple[int, dict]:
    flat = faiss.IndexFlatIP(64)
    flat.add(cents)
    t0 = time.time()
    _, exact = flat.search(x, 1)
    table = {"brute_points_per_s": round(len(x) / (time.time() - t0))}
    chosen = EFS[-1]
    for ef in EFS:
        ix = hnsw(cents, ef)
        t1 = time.time()
        _, got = ix.search(x, 1)
        agree = float((got[:, 0] == exact[:, 0]).mean())
        table[str(ef)] = {"agreement_top1": round(agree, 5), "points_per_s": round(len(x) / (time.time() - t1))}
        if agree >= MIN_AGREEMENT and chosen == EFS[-1] and ef != EFS[-1]:
            chosen = ef
    return chosen, table


def save_grid(path: Path, offs: np.ndarray, a: np.ndarray, n_cells: int) -> None:
    grid = np.full(n_cells, NONE, np.uint32)
    grid[offs] = a
    tmp = path.with_suffix(".tmp.npz")
    np.savez_compressed(tmp, assignment=grid)
    tmp.replace(path)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--label", required=True)
    p.add_argument("--centroids", type=Path, required=True)
    args = p.parse_args()
    faiss.omp_set_num_threads(os.cpu_count())
    layer, plan = layer_and_subset()
    cents = np.load(args.centroids).astype(np.float32)
    k = len(cents)
    work = DATA / "work" / f"assign-{args.label}"
    vdir = DATA / "work" / "valid"
    gdir = work / "grids"
    for d in (work, vdir, gdir):
        d.mkdir(parents=True, exist_ok=True)
    check = random_cells(layer, 1_000_000, 7)
    ef, ef_table = choose_ef(cents, check)
    index = hnsw(cents, ef)
    log("ef", chosen=ef, table=ef_table)
    timing = {"read_s": 0.0, "decode_s": 0.0, "assign_s": 0.0}

    def prep(spec: tuple[int, int]) -> tuple:
        t, s = spec
        t0 = time.time()
        block = np.array(layer.vectors(t)[s : s + CHUNK])  # a copy: the read from the SSD happens here
        t1 = time.time()
        ok = np.flatnonzero(block[:, 0] != MASKED)
        f = unit(block[ok]) if len(ok) else np.empty((0, 64), np.float32)
        return t, s, (ok + s).astype(np.uint32), f, t1 - t0, time.time() - t1

    todo = [t for t in range(len(layer.tiles)) if not (work / f"a-{t:04d}.npy").exists()]
    specs = [(t, s) for t in todo for s in range(0, layer.tiles[t].n_cells, CHUNK)]
    t_start, cells = time.time(), 0
    per_tile: dict[int, tuple[list, list]] = {}
    grid_pool = ThreadPoolExecutor(4)
    grid_jobs = []
    with ThreadPoolExecutor(DECODE_THREADS) as pool:
        it = iter(specs)
        pending = deque(pool.submit(prep, s) for s in (next(it, None) for _ in range(2 * DECODE_THREADS)) if s)
        while pending:
            t, s, offs, f, rs, ds = pending.popleft().result()
            nxt = next(it, None)
            if nxt is not None:
                pending.append(pool.submit(prep, nxt))
            timing["read_s"] += rs
            timing["decode_s"] += ds
            t0 = time.time()
            if len(f):
                _, lab = index.search(f, 1)
                a = lab[:, 0].astype(np.uint32)
            else:
                a = np.empty(0, np.uint32)
            timing["assign_s"] += time.time() - t0
            cells += len(f)
            o_list, a_list = per_tile.setdefault(t, ([], []))
            o_list.append(offs)
            a_list.append(a)
            if s + CHUNK >= layer.tiles[t].n_cells:  # last chunk of the tile
                offs_t, a_t = np.concatenate(o_list), np.concatenate(a_list)
                del per_tile[t]
                if (a_t >= k).any():
                    raise ValueError(f"tile {t}: cluster id out of range")
                vpath = vdir / f"{t:04d}.npy"
                if not vpath.exists():
                    np.save(vpath, offs_t)
                np.save(work / f"a-{t:04d}.npy", a_t)
                grid_jobs.append(
                    grid_pool.submit(save_grid, gdir / f"{layer.tiles[t].tile_id}.npz", offs_t, a_t, layer.tiles[t].n_cells)
                )
                if t % 10 == 0:
                    log("tile", t=t, of=len(layer.tiles), cells=cells, s=round(time.time() - t_start))
    for j in grid_jobs:
        j.result()
    grid_pool.shutdown()
    wall = time.time() - t_start
    sizes = np.zeros(k, np.int64)
    for t in range(len(layer.tiles)):
        sizes += np.bincount(np.load(work / f"a-{t:04d}.npy"), minlength=k)
    np.save(work / "sizes.npy", sizes)
    manifest = [
        {
            "tile_id": m.tile_id,
            "zone": m.zone,
            "epsg": m.epsg,
            "transform": list(m.transform),
            "height": m.height,
            "width": m.width,
            "valid_cells": m.valid_cells,
            "file": f"grids/{m.tile_id}.npz",
        }
        for m in layer.tiles
    ]
    write_json(work / "manifest.json", {"label": args.label, "k": k, "centroids": str(args.centroids), "tiles": manifest,
                                         "encoding": "uint32 row-major (as stored, south-up rows), 0xFFFFFFFF = masked"})
    res = {
        "label": args.label,
        "k": k,
        "ef": ef,
        "ef_table": ef_table,
        "tiles": len(layer.tiles),
        "tiles_assigned_now": len(todo),
        "n_valid": layer.n_valid,
        "cells_assigned_now": cells,
        "wall_s": round(wall, 1),
        "cells_per_s_wall": round(cells / wall) if cells else None,
        "cells_per_s_assign": round(cells / timing["assign_s"]) if timing["assign_s"] else None,
        "cells_per_s_read_per_thread": round(cells / timing["read_s"]) if timing["read_s"] else None,
        "cells_per_s_decode_per_thread": round(cells / timing["decode_s"]) if timing["decode_s"] else None,
        "decode_threads": DECODE_THREADS,
        "timing": {k2: round(v, 1) for k2, v in timing.items()},
        "sizes": size_stats(sizes),
    }
    write_json(work / "assign.json", res)
    for f in ("assign.json", "manifest.json", "sizes.npy"):
        upload(work / f, f"assign-{args.label}/{f}")
    upload(gdir, f"assign-{args.label}/grids")
    log("done", **{k2: v for k2, v in res.items() if k2 not in ("ef_table", "sizes")})


def size_stats(sizes: np.ndarray) -> dict:
    s = np.sort(sizes)
    n = len(s)
    gini = float((2 * np.arange(1, n + 1) - n - 1) @ s / (n * s.sum())) if s.sum() else None
    top = s[::-1]
    return {
        "clusters": n,
        "empty": int((s == 0).sum()),
        "min": int(s[0]),
        "median": float(np.median(s)),
        "mean": float(s.mean()),
        "p99": float(np.percentile(s, 99)),
        "max": int(s[-1]),
        "largest10": top[:10].tolist(),
        "share_in_largest_1pct": round(float(top[: max(1, n // 100)].sum() / s.sum()), 4),
        "gini": round(gini, 4) if gini is not None else None,
    }


if __name__ == "__main__":
    main()
