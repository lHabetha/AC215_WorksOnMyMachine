"""Recall simulation for every compressed first-pass variant in ONE streaming pass over the layer (PLAN Task 11).

    python -m bench40m.simulate --exact-run RUN_ID [--level 40 --basis-level 40 --workers 12]
                                [--limit N | --tiles T ...] [--data-dir /mnt/data]

Per (variant, query) it keeps the top C_max approximate scores over all valid cells, the number of further cells
tied with the last of them, and the approximate scores of the exact top cells; topk.expected_recall turns these
into recall@K after an exact re-rank of C candidates for every K and C <= C_max, without storing candidate ids.
Approximate scores are asymmetric: the cell is compressed, the query is not. Codes follow FAISS's ScalarQuantizer
(bench40m.quant), so b in {4, 6, 8} are what FAISS returns.
"""

import argparse
import hashlib
import json
import multiprocessing
import time
from collections.abc import Iterator
from concurrent.futures import Executor, ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from bench40m import layersel, runinfo
from bench40m.pca import basis_files, basis_for, sample_valid_rows
from bench40m.quant import decode, encode, fit_ranges
from bench40m.topk import expected_recall, merge_top_scores_ties
from earthgrep.aef import MASKED
from earthgrep.config import Settings
from earthgrep.runlog import get_logger
from earthgrep_index.layerview import LayerView, dequantise_rows, internal_ids

log = get_logger("simulate")

KS_PCA = (16, 24, 32, 48)
BITS = (4, 5, 6, 8)
VARIANTS = (
    [{"name": f"pca{k}-b{b}", "basis": "pca", "k": k, "bits": b} for k in KS_PCA for b in BITS]
    + [{"name": f"pca{k}-float", "basis": "pca", "k": k, "bits": None} for k in KS_PCA]
    + [{"name": f"raw64-b{b}", "basis": "raw", "k": 64, "bits": b} for b in BITS]
    + [{"name": "sign64", "basis": "sign", "k": 64, "bits": 1}]
)
SHARD_FORMAT = (
    2  # bump whenever a shard's contents change meaning (2: + extra_eq tie counts), so old shards are refused
)
C_MAX = 500_000  # 50 x K for K = 10,000
CHUNK = 1 << 19  # cells per block and worker: 128 MB float32 per 64-column copy
RANGE_SAMPLE = 10_000_000
RANGE_Q = 0.001


def fit_variant_ranges(layer: LayerView, basis: np.ndarray, n: int, seed: int) -> dict:
    """Per-component ranges of a fixed random sample of valid cells, in the PCA basis and in the original basis."""
    f = dequantise_rows(sample_valid_rows(layer, n, seed)[1])
    pca_lo, pca_hi = fit_ranges(f @ basis.astype(np.float32), RANGE_Q)
    raw_lo, raw_hi = fit_ranges(f, RANGE_Q)
    return {"pca_lo": pca_lo, "pca_hi": pca_hi, "raw_lo": raw_lo, "raw_hi": raw_hi}


def approx_scores(f: np.ndarray, var: dict, basis: np.ndarray, ranges: dict, q: np.ndarray) -> np.ndarray:
    """(n, nq) approximate scores of de-quantised cells f (n, 64) against unit queries q (nq, 64)."""
    q = np.asarray(q, np.float32)
    if var["basis"] == "sign":
        return np.where(f > 0, np.float32(1), np.float32(-1)) @ q.T
    if var["basis"] == "raw":
        return (
            decode(
                encode(f, ranges["raw_lo"], ranges["raw_hi"], var["bits"]),
                ranges["raw_lo"],
                ranges["raw_hi"],
                var["bits"],
            )
            @ q.T
        )
    b, k = basis.astype(np.float32), var["k"]
    y = f @ b[:, :k]
    if var["bits"] is not None:
        lo, hi = ranges["pca_lo"][:k], ranges["pca_hi"][:k]
        y = decode(encode(y, lo, hi, var["bits"]), lo, hi, var["bits"])
    return y @ (q @ b[:, :k]).T


def _chunk_scores(f: np.ndarray, variants: list[dict], basis: np.ndarray, ranges: dict, q: np.ndarray) -> list:
    """approx_scores for all variants at once, sharing work: one projection, one encode/decode of the widest PCA
    prefix per bit width (components are quantised independently, so a prefix of the codes is the k-dim code)."""
    q = np.asarray(q, np.float32)
    b = basis.astype(np.float32)
    kmax = max((v["k"] for v in variants if v["basis"] == "pca"), default=0)
    y = f @ b[:, :kmax] if kmax else None
    qp = q @ b[:, :kmax] if kmax else None
    decoded = {}
    for bits in {v["bits"] for v in variants if v["basis"] == "pca" and v["bits"] is not None}:
        lo, hi = ranges["pca_lo"][:kmax], ranges["pca_hi"][:kmax]
        decoded[bits] = decode(encode(y, lo, hi, bits), lo, hi, bits)
    out = []
    for v in variants:
        if v["basis"] == "pca":
            src = y if v["bits"] is None else decoded[v["bits"]]
            out.append(src[:, : v["k"]] @ qp[:, : v["k"]].T)
        else:
            out.append(approx_scores(f, v, basis, ranges, q))
    return out


def _simulate_shard(
    layer: LayerView,
    tiles: list[int],
    q: np.ndarray,
    exact_ids: np.ndarray,
    variants: list[dict],
    basis: np.ndarray,
    ranges: dict,
    c_max: int,
    chunk: int,
) -> dict:
    nv, nq, top_n = len(variants), len(q), exact_ids.shape[1]
    tops = [[np.empty(0, np.float32) for _ in range(nq)] for _ in range(nv)]
    extra = np.zeros((nv, nq), np.int64)
    # Scores at or above a stream's current c_max-th value wait in `pending` and are merged once c_max of them have
    # gathered (the profile: merging every chunk spent 94 % of the time sorting); the merge is associative and counts
    # ties exactly however many values arrive at once.
    pending: list[list[list[np.ndarray]]] = [[[] for _ in range(nq)] for _ in range(nv)]
    n_pending = np.zeros((nv, nq), np.int64)
    bound = np.full((nv, nq), -np.inf, np.float32)  # each stream's c_max-th score once it holds c_max

    def flush(vi: int, j: int) -> None:
        new = np.concatenate(pending[vi][j])
        tops[vi][j], extra[vi, j] = merge_top_scores_ties(tops[vi][j], int(extra[vi, j]), new, c_max, sort=False)
        if len(tops[vi][j]) >= c_max:
            bound[vi, j] = tops[vi][j].min()
        pending[vi][j], n_pending[vi, j] = [], 0

    at_exact = np.full((nv, nq, top_n), np.nan, np.float32)
    union = np.unique(exact_ids)
    order = [np.argsort(exact_ids[j]) for j in range(nq)]
    sorted_ids = [exact_ids[j][order[j]] for j in range(nq)]
    n_valid = 0
    t0 = time.time()
    for done, t in enumerate(tiles, 1):
        vectors = layer.vectors(t)
        for start in range(0, len(vectors), chunk):
            block = np.asarray(vectors[start : start + chunk])
            ok = block[:, 0] != MASKED
            if not ok.any():
                continue
            f = dequantise_rows(block[ok])
            ids = internal_ids(t, start + np.flatnonzero(ok))
            pos = np.searchsorted(union, ids).clip(max=len(union) - 1)
            hit = np.flatnonzero(union[pos] == ids)  # cells that are in some query's exact top list
            for vi, s in enumerate(_chunk_scores(f, variants, basis, ranges, q)):
                thr = bound[vi]
                for j in np.flatnonzero((s >= thr).any(axis=0)):
                    col = s[:, j]
                    pending[vi][j].append(col[col >= thr[j]])
                    n_pending[vi, j] += len(pending[vi][j][-1])
                    if n_pending[vi, j] >= c_max:
                        flush(vi, j)
                for j in range(nq):
                    r = np.searchsorted(sorted_ids[j], ids[hit]).clip(max=top_n - 1)
                    m = sorted_ids[j][r] == ids[hit]
                    at_exact[vi, j, order[j][r[m]]] = s[hit[m], j]
            n_valid += int(ok.sum())
        log.info(
            "shard progress",
            extra={
                "first_tile": tiles[0],
                "tiles_done": done,
                "of": len(tiles),
                "cells": n_valid,
                "cells_per_s": round(n_valid / (time.time() - t0)),
            },
        )
    top = np.full((nv, nq, c_max), -np.inf, np.float32)
    for vi in range(nv):
        for j in range(nq):
            if pending[vi][j]:
                flush(vi, j)
            top[vi, j, : len(tops[vi][j])] = np.sort(tops[vi][j])[::-1]
    return {"approx_top": top, "extra_eq": extra, "approx_at_exact": at_exact, "n_valid": n_valid}


# --processes: the per-chunk merging is Python-level work that holds the GIL, so threads stalled at ~8 busy cores on
# 64 vCPU (15 Oct 2026). Forked workers inherit the job (layer memmaps included) through this module global instead
# of pickling it, and leave their result in the shard file. The fork context is explicit: Python 3.14 defaults to
# forkserver on Linux.
_FORK_JOB: dict = {}


@contextmanager
def _fork_job(job: dict) -> Iterator[None]:
    """Publish the job before the pool exists (workers fork from this state), and clear it afterwards."""
    _FORK_JOB.update(job)
    try:
        yield
    finally:
        _FORK_JOB.clear()


def _pool(workers: int, processes: bool) -> Executor:
    if processes:
        return ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("fork"))
    return ThreadPoolExecutor(workers)


def _shard_path(shard_dir: Path, i: int) -> Path:
    return Path(shard_dir) / f"shard-{i:04d}.npz"


def _run_shard(i: int, job: dict) -> None:
    """Compute shard i into its file unless a finished file is there (resume)."""
    path = _shard_path(job["shard_dir"], i)
    if path.exists():
        return
    res = _simulate_shard(
        job["layer"],
        job["groups"][i],
        job["q"],
        job["exact_ids"],
        job["variants"],
        job["basis"],
        job["ranges"],
        job["c_max"],
        job["chunk"],
    )
    tmp = path.with_suffix(".tmp.npz")
    np.savez(tmp, **res)
    tmp.replace(path)


def _run_shard_forked(i: int) -> None:
    _run_shard(i, _FORK_JOB)


def _time_group_forked(group: list[int]) -> int:
    j = _FORK_JOB
    return int(
        _simulate_shard(
            j["layer"], group, j["q"], j["exact_ids"], j["variants"], j["basis"], j["ranges"], C_MAX, CHUNK
        )["n_valid"]
    )


def _fingerprint(
    layer: LayerView,
    q: np.ndarray,
    exact_ids: np.ndarray,
    variants: list[dict],
    basis: np.ndarray,
    ranges: dict,
    c_max: int,
    chunk: int,
    groups: list[list[int]],
) -> str:
    h = hashlib.sha256()
    for part in (
        q.astype(np.float32).tobytes(),
        exact_ids.tobytes(),
        basis.astype(np.float64).tobytes(),
        *(ranges[k].tobytes() for k in sorted(ranges)),
        json.dumps([SHARD_FORMAT, layer.tile_ids, [v["name"] for v in variants], c_max, chunk, groups]).encode(),
    ):
        h.update(part)
    return h.hexdigest()[:16]


def simulate(
    layer: LayerView,
    q: np.ndarray,
    exact_ids: np.ndarray,
    variants: list[dict],
    basis: np.ndarray,
    ranges: dict,
    c_max: int,
    workers: int,
    shard_dir: Path,
    chunk: int = CHUNK,
    processes: bool = False,
) -> dict:
    """approx_top (V, nq, c_max) descending (-inf padded when fewer cells), extra_eq (V, nq) further cells tied with
    its last value, approx_at_exact (V, nq, top_n) in exact rank order, n_valid. One shard per worker (each shard
    file holds V x nq x c_max floats); finished shards are reused by a re-run with the same inputs."""
    shard_dir = Path(shard_dir)
    shard_dir.mkdir(parents=True, exist_ok=True)
    # one contiguous tile range per worker: a shard file holds V x nq x (c_max + 1) floats (~3.6 GB at full size)
    groups = [g.tolist() for g in np.array_split(np.arange(len(layer.tiles)), min(len(layer.tiles), workers))]
    fp = _fingerprint(layer, q, exact_ids, variants, basis, ranges, c_max, chunk, groups)
    fp_path = shard_dir / "fingerprint.txt"
    if fp_path.exists() and fp_path.read_text() != fp:
        raise ValueError(f"{shard_dir} holds shards of a different simulation")
    fp_path.write_text(fp)

    job = {
        "layer": layer,
        "groups": groups,
        "q": q,
        "exact_ids": exact_ids,
        "variants": variants,
        "basis": basis,
        "ranges": ranges,
        "c_max": c_max,
        "chunk": chunk,
        "shard_dir": shard_dir,
    }
    with _fork_job(job), _pool(workers, processes) as pool:
        if processes:
            list(pool.map(_run_shard_forked, range(len(groups))))
        else:
            list(pool.map(lambda i: _run_shard(i, job), range(len(groups))))
    parts = []
    for i in range(len(groups)):
        z = np.load(_shard_path(shard_dir, i))
        parts.append({k: z[k] if z[k].ndim else int(z[k]) for k in z.files})
    nv, nq = len(variants), len(q)
    top = np.full((nv, nq, c_max), -np.inf, np.float32)
    extra = np.zeros((nv, nq), np.int64)
    for vi in range(nv):
        for j in range(nq):
            merged, ex_eq = np.empty(0, np.float32), 0
            for p in parts:
                vals = p["approx_top"][vi, j]
                vals = vals[np.isfinite(vals)]
                merged, ex_eq = merge_top_scores_ties(merged, ex_eq, vals, c_max)
                # a shard's uncounted ties equal its last kept value, which is never above the merged boundary
                if len(vals) == c_max and len(merged) == c_max and vals[-1] == merged[-1]:
                    ex_eq += int(p["extra_eq"][vi, j])
            extra[vi, j] = ex_eq
            top[vi, j, : len(merged)] = merged
    at_exact = np.fmax.reduce([p["approx_at_exact"] for p in parts])
    n_valid = sum(p["n_valid"] for p in parts)
    if n_valid != layer.n_valid:
        raise ValueError(f"simulated {n_valid} valid cells, the layer has {layer.n_valid}")
    missing = int(np.isnan(at_exact).sum())
    if missing:
        raise ValueError(f"{missing} exact top cells were not met in the pass (exact run from another layer?)")
    return {"approx_top": top, "extra_eq": extra, "approx_at_exact": at_exact, "n_valid": n_valid}


def project(
    layer: LayerView,
    q: np.ndarray,
    exact_ids: np.ndarray,
    variants: list[dict],
    basis: np.ndarray,
    ranges: dict,
    workers: int,
    tiles_per_worker: int,
    processes: bool = False,
) -> dict:
    """Run the real shard code on evenly spaced tiles, one group per worker in parallel, and scale its rate to the
    whole layer (amendment A2: report the projected full pass before launching it)."""
    picks = np.linspace(0, len(layer.tiles) - 1, workers * tiles_per_worker).round().astype(int)
    groups = [picks[i::workers].tolist() for i in range(workers)]
    job = {"layer": layer, "q": q, "exact_ids": exact_ids, "variants": variants, "basis": basis, "ranges": ranges}
    t0 = time.time()
    with _fork_job(job), _pool(workers, processes) as pool:
        if processes:
            cells = sum(pool.map(_time_group_forked, groups))
        else:
            cells = sum(
                pool.map(
                    lambda g: int(
                        _simulate_shard(layer, g, q, exact_ids, variants, basis, ranges, C_MAX, CHUNK)["n_valid"]
                    ),
                    groups,
                )
            )
    secs = time.time() - t0
    return {
        "tiles_timed": len(picks),
        "cells_timed": cells,
        "seconds": round(secs, 1),
        "cells_per_s": round(cells / secs),
        "projected_pass_h": round(layer.n_valid / (cells / secs) / 3600, 2),
    }


def recall_table(
    approx_top: np.ndarray,
    extra_eq: np.ndarray,
    at_exact: np.ndarray,
    variant_names: list[str],
    query_ids: list[str],
    n_valid: int,
    ks: tuple = (100, 1_000, 10_000),
    ys: tuple = (1, 2, 5, 10, 20, 50),
) -> dict:
    """table[variant][query][K][y] = expected recall@K after an exact re-rank of C = y*K candidates."""
    out: dict = {}
    for vi, v in enumerate(variant_names):
        out[v] = {}
        for j, qid in enumerate(query_ids):
            top = approx_top[vi, j][np.isfinite(approx_top[vi, j])]
            out[v][qid] = {
                str(k): {
                    str(y): round(expected_recall(at_exact[vi, j], top, k, y * k, n_valid, int(extra_eq[vi, j])), 6)
                    for y in ys
                    if y * k <= len(top) or y * k >= n_valid
                }
                for k in ks
                if k <= at_exact.shape[2]
            }
    return out


def sim_work_dir(data_dir: Path, exact_run: str, basis_hash: str) -> Path:
    """Shards of one simulation: per exact run (level, queries) and PCA basis (--basis-level)."""
    return Path(data_dir) / "work" / f"sim-{exact_run}-{basis_hash[:8]}"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--exact-run", required=True)
    p.add_argument("--data-dir", type=Path, default=Settings().data_dir)
    p.add_argument("--year", type=int, default=2024)
    p.add_argument("--level", type=int, default=40)
    p.add_argument("--basis-level", type=int, default=40, help="the PCA basis of this level (results/)")
    p.add_argument("--workers", type=int, default=12)
    layersel.add_args(p)
    p.add_argument("--project", type=int, help="time N evenly spaced tiles per worker, print the projected pass, exit")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--processes", action="store_true", help="forked worker processes instead of threads (GIL)")
    args = p.parse_args()
    params = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    layer = layersel.open_layer(args.data_dir / "layers" / str(args.year) / f"l{args.level}", args.limit, args.tiles)
    runinfo.check_run(args.data_dir, args.exact_run, args.level)
    ex = dict(np.load(args.data_dir / "runs" / args.exact_run / "exact.npz"))
    if list(ex["tile_ids"]) != layer.tile_ids:
        raise ValueError("exact run was computed on other tiles than this layer")
    basis, _, bh = basis_for(*basis_files(args.basis_level, args.year))
    run_id, run_dir = runinfo.start(
        params | {"variants": [v["name"] for v in VARIANTS], "c_max": C_MAX}, args.data_dir, "simulate"
    )
    t0 = time.time()
    ranges = fit_variant_ranges(layer, basis, min(RANGE_SAMPLE, layer.n_valid // 2), args.seed)
    np.savez(run_dir / "ranges.npz", **ranges)
    t1 = time.time()
    if args.project:
        proj = project(layer, ex["q"], ex["ids"], VARIANTS, basis, ranges, args.workers, args.project, args.processes)
        runinfo.finish(run_dir, {"ranges_s": round(t1 - t0, 1)}, projection=proj, basis_hash=bh)
        print(json.dumps({"run_id": run_id, "ranges_s": round(t1 - t0, 1)} | proj))
        return
    c_max = min(C_MAX, layer.n_valid)
    fp_dir = sim_work_dir(args.data_dir, args.exact_run, bh)
    sim = simulate(
        layer, ex["q"], ex["ids"], VARIANTS, basis, ranges, c_max, args.workers, fp_dir, processes=args.processes
    )
    t2 = time.time()
    np.savez(run_dir / "sim.npz", **sim, variants=np.array([v["name"] for v in VARIANTS]), query_ids=ex["query_ids"])
    table = recall_table(
        sim["approx_top"],
        sim["extra_eq"],
        sim["approx_at_exact"],
        [v["name"] for v in VARIANTS],
        ex["query_ids"].tolist(),
        sim["n_valid"],
    )
    (run_dir / "recall.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "exact_run": args.exact_run,
                "basis_hash": bh,
                "c_max": c_max,
                "n_valid": sim["n_valid"],
                "recall": table,
            }
        )
    )
    timings = {
        "ranges_s": round(t1 - t0, 1),
        "pass_s": round(t2 - t1, 1),
        "cells_per_s": round(sim["n_valid"] / (t2 - t1)),
    }
    runinfo.finish(run_dir, timings, basis_hash=bh)
    print(json.dumps({"run_id": run_id} | timings))


if __name__ == "__main__":
    main()
