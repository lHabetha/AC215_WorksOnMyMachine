"""Does this machine fit a RAM-resident scan? Memory bandwidth and brute-force scan speed against thread count.

    python -m bench40m.machinefit [--level 40 --threads 1 8 16 32 64 --data-dir /mnt/data]

On an otherwise idle machine (refuses to start under load): STREAM-style kernels (read-only sum, copy, triad over
float64 arrays of --stream-gb each, best of 3), then every valid cell of the layer loaded into RAM as int8 rows and
scanned once per thread count with the exact int8 score (sign(v) v^2 de-quantisation, dataset README
https://developers.google.com/earth-engine/guides/aef_on_gcs_readme, folded into the query), counting cells above a
threshold; and a PCA-32 4-bit layout (16 B per cell, random codes: scan speed does not depend on the values) scanned
with Phase F's byte-LUT kernel (ivf._count). Fewer than 16 threads scan 1/8 of the cells (same rate, less waiting).
"""

import argparse
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numba
import numpy as np

from bench40m import runinfo
from bench40m.ivf import _count as lut_count
from earthgrep.aef import MASKED
from earthgrep.config import Settings
from earthgrep_index.layerview import SCALE, LayerView

BLOCK = 1 << 16  # rows per parallel work item
MAX_LOAD1 = 4.0  # 1-minute load average above which the machine is not idle


# fastmath: lets LLVM reorder the float reductions into AVX-512 lanes. Without it the loops run scalar and turn
# compute-bound, which would hide the memory-bandwidth limit this module is looking for.
@numba.njit(parallel=True, cache=True, fastmath=True)
def read_sum(a: np.ndarray) -> float:
    s = 0.0
    for i in numba.prange(len(a)):
        s += a[i]
    return s


@numba.njit(parallel=True, cache=True)
def copy(src: np.ndarray, dst: np.ndarray) -> None:
    for i in numba.prange(len(src)):
        dst[i] = src[i]


@numba.njit(parallel=True, cache=True)
def triad(a: np.ndarray, b: np.ndarray, c: np.ndarray, s: float) -> None:
    for i in numba.prange(len(a)):
        a[i] = b[i] + s * c[i]


@numba.njit(parallel=True, cache=True, fastmath=True)
def int8_count(rows: np.ndarray, starts: np.ndarray, ends: np.ndarray, qs: np.ndarray, thr: float) -> np.ndarray:
    """Cells per block whose exact score sum_j qs_j v_j |v_j| reaches thr (qs = q / 127.5^2)."""
    counts = np.zeros(len(starts), np.int64)
    for i in numba.prange(len(starts)):
        c = 0
        for r in range(starts[i], ends[i]):
            s = np.float32(0.0)
            for j in range(rows.shape[1]):
                v = np.float32(rows[r, j])
                s += qs[j] * v * abs(v)
            if s >= thr:
                c += 1
        counts[i] = c
    return counts


def blocks(n: int, size: int = BLOCK) -> tuple[np.ndarray, np.ndarray]:
    starts = np.arange(0, n, size, dtype=np.int64)
    return starts, np.minimum(starts + size, n)


def load_valid_rows(layer: LayerView, threads: int) -> np.ndarray:
    """Every valid cell of the layer as int8 (n_valid, 64) rows in RAM, in layer order."""
    counts = np.array([t.valid_cells for t in layer.tiles], np.int64)
    offs = np.concatenate([[0], np.cumsum(counts)])
    out = np.empty((int(offs[-1]), 64), np.int8)

    def one(t: int) -> None:
        v = np.asarray(layer.vectors(t))
        rows = v[v[:, 0] != MASKED]
        if len(rows) != counts[t]:
            raise ValueError(f"tile {layer.tiles[t].tile_id}: {len(rows)} valid rows, sidecar says {counts[t]}")
        out[offs[t] : offs[t + 1]] = rows

    with ThreadPoolExecutor(threads) as pool:
        list(pool.map(one, range(len(layer.tiles))))
    return out


def _best_of(fn: object, reps: int = 3) -> float:
    times = []
    for _ in range(reps):
        t0 = time.perf_counter()
        fn()
        times.append(time.perf_counter() - t0)
    return min(times)


def stream(threads: list[int], gb: float) -> list[dict]:
    n = int(gb * 1e9 / 8)
    a, b, c = np.ones(n), np.full(n, 2.0), np.full(n, 3.0)
    read_sum(a[:1000]), copy(a[:1000], b[:1000]), triad(a[:1000], b[:1000], c[:1000], 3.0)  # compile
    out = []
    for th in threads:
        numba.set_num_threads(th)
        t_read = _best_of(lambda: read_sum(a))
        t_copy = _best_of(lambda: copy(b, a))
        t_triad = _best_of(lambda: triad(a, b, c, 3.0))
        out.append(
            {
                "threads": th,
                "read_GB_s": round(8 * n / t_read / 1e9, 1),
                "copy_GB_s": round(16 * n / t_copy / 1e9, 1),
                "triad_GB_s": round(24 * n / t_triad / 1e9, 1),
            }
        )
        print(json.dumps(out[-1]), flush=True)
    return out


def scans(rows: np.ndarray, codes: np.ndarray, threads: list[int], seed: int) -> list[dict]:
    rng = np.random.default_rng(seed)
    q = rng.normal(size=64).astype(np.float32)
    qs = (q / np.linalg.norm(q) * SCALE).astype(np.float32)
    lut = rng.normal(size=(codes.shape[1], 256)).astype(np.float32)
    s0, e0 = blocks(1000)
    int8_count(rows[:1000], s0, e0, qs, 0.5), lut_count(codes[:1000], s0, e0, lut, 0.5)  # compile
    out = []
    for th in threads:
        numba.set_num_threads(th)
        part = 1 if th >= 16 else 8
        n8, n4 = len(rows) // part, len(codes) // part
        st, en = blocks(n8)
        t0 = time.perf_counter()
        int8_count(rows, st, en, qs, 0.5)
        t8 = time.perf_counter() - t0
        st, en = blocks(n4)
        t0 = time.perf_counter()
        lut_count(codes, st, en, lut, 0.0)
        t4 = time.perf_counter() - t0
        out.append(
            {
                "threads": th,
                "int8": {
                    "cells": n8,
                    "s": round(t8, 2),
                    "cells_per_s": round(n8 / t8),
                    "GB_s": round(64 * n8 / t8 / 1e9, 1),
                },
                "pca32_int4": {
                    "cells": n4,
                    "s": round(t4, 2),
                    "cells_per_s": round(n4 / t4),
                    "GB_s": round(codes.shape[1] * n4 / t4 / 1e9, 1),
                },
            }
        )
        print(json.dumps(out[-1]), flush=True)
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--level", type=int, default=40)
    p.add_argument("--year", type=int, default=2024)
    p.add_argument("--threads", type=int, nargs="+", default=[1, 8, 16, 32, 64])
    p.add_argument("--stream-gb", type=float, default=8.0, help="size of each STREAM array")
    p.add_argument("--int4-share", type=float, default=0.25, help="4-bit codes for this share of the valid cells")
    p.add_argument("--load-threads", type=int, default=32)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--data-dir", type=Path, default=Settings().data_dir)
    args = p.parse_args()
    load1 = os.getloadavg()[0]
    if load1 > MAX_LOAD1:
        raise RuntimeError(f"load average {load1:.1f} > {MAX_LOAD1}: timing needs an otherwise idle machine")
    params = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    run_id, run_dir = runinfo.start(params, args.data_dir, "machinefit")
    res: dict = {"run_id": run_id, "load_avg_before": os.getloadavg()}
    res["stream"] = stream(args.threads, args.stream_gb)
    layer = LayerView(args.data_dir / "layers" / str(args.year) / f"l{args.level}")
    t0 = time.time()
    rows = load_valid_rows(layer, args.load_threads)
    load_s = time.time() - t0
    res["load"] = {"cells": len(rows), "bytes": int(rows.nbytes), "s": round(load_s, 1)}
    codes = np.random.default_rng(args.seed).integers(
        0, 256, size=(int(len(rows) * args.int4_share), 16), dtype=np.uint8
    )
    res["scan"] = scans(rows, codes, args.threads, args.seed)
    res["load_avg_after"] = os.getloadavg()
    (run_dir / "machinefit.json").write_text(json.dumps(res, indent=1))
    runinfo.finish(run_dir, {"load_s": res["load"]["s"]})
    print(json.dumps({"run_id": run_id}))


if __name__ == "__main__":
    main()
