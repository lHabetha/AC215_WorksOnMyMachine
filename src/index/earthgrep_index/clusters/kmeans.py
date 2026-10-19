"""Spherical k-means with an explicit iteration loop (the baseline model of the index).

Why not faiss.Kmeans: FAISS sums its objective in float32; with tens of millions of points at cosine ~0.96 the sum
stuck at 2**24 and FAISS stopped after 3 iterations, reading it as converged (Experiment 3,
experiments/cluster10m/scripts/c10/train2.py). Here each iteration
  1. assigns every training point to its nearest centroid exactly (FAISS IndexFlatIP, inner product),
  2. sets each centroid to the normalised sum of its points, accumulated in float64,
  3. re-seeds empty clusters by splitting the largest (FAISS's rule: perturb two copies in opposite directions),
  4. records the objective = mean cosine of the points to their assigned centroid, summed in float64.
Stop when the relative change of the objective is < tol in two consecutive iterations, or after max_iter.
Initial centroids: k distinct training points drawn with `seed`.
"""

import time
from collections.abc import Callable
from typing import Any

import numpy as np

EPS = 1.0 / 1024  # FAISS's split perturbation


def unit_rows(v: np.ndarray) -> np.ndarray:
    from earthgrep_index.layerview import dequantise_rows

    f = dequantise_rows(v)
    f /= np.maximum(np.linalg.norm(f, axis=1, keepdims=True), 1e-12)
    return f


HNSW_M = 32
EFS = (16, 24, 32, 48, 64, 96)
MIN_AGREEMENT = 0.999  # Experiment 3's rule for picking efSearch


def centroid_index(cents: np.ndarray, ef: int | None) -> Any:
    """Inner-product index over the centroids: exact (FAISS IndexFlatIP) when ef is None, else an HNSW graph (M 32,
    efConstruction 200) searched with efSearch = ef. At k = 65,536 exact search costs ~45 PFLOP for 5.4 B cells
    (~4 h on 64 vCPU), HNSW ~2.3 M cells/s (Experiment 3)."""
    import faiss

    c = np.ascontiguousarray(cents, np.float32)
    if ef is None:
        index = faiss.IndexFlatIP(c.shape[1])
    else:
        index = faiss.IndexHNSWFlat(c.shape[1], HNSW_M, faiss.METRIC_INNER_PRODUCT)
        index.hnsw.efConstruction = 200
    index.add(c)
    if ef is not None:
        index.hnsw.efSearch = ef
    return index


def choose_ef(cents: np.ndarray, x: np.ndarray) -> tuple[int, dict]:
    """Smallest efSearch in EFS whose top-1 agreement with brute force on x is >= MIN_AGREEMENT (else the largest),
    with the measured agreement and speed of every value."""
    t0 = time.time()
    _, exact = centroid_index(cents, None).search(x, 1)
    table: dict = {"brute_cells_per_s": round(len(x) / (time.time() - t0)), "n": len(x)}
    chosen = None
    for ef in EFS:
        ix = centroid_index(cents, ef)
        t1 = time.time()
        _, got = ix.search(x, 1)
        agree = float((got[:, 0] == exact[:, 0]).mean())
        table[str(ef)] = {"agreement_top1": round(agree, 5), "cells_per_s": round(len(x) / (time.time() - t1))}
        if agree >= MIN_AGREEMENT:
            chosen = ef
            break
    return chosen or EFS[-1], table


def _nearest(cents: np.ndarray, x: np.ndarray, ef: int | None = None) -> tuple[np.ndarray, np.ndarray]:
    sims, lab = centroid_index(cents, ef).search(x, 1)
    return sims[:, 0], lab[:, 0]


def _update(x: np.ndarray, lab: np.ndarray, k: int, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray, int]:
    from scipy import sparse

    n = len(x)
    onehot = sparse.csr_matrix((np.ones(n, np.float64), (lab, np.arange(n))), shape=(k, n))
    sums = np.asarray(onehot @ x.astype(np.float64))
    counts = np.bincount(lab, minlength=k).astype(np.float64)
    sizes = counts.copy()
    cents = sums / np.maximum(np.linalg.norm(sums, axis=1, keepdims=True), 1e-30)
    empty = np.flatnonzero(counts == 0)
    for c in empty:
        j = int(np.argmax(counts))
        noise = rng.normal(size=cents.shape[1]) * EPS
        cents[c], cents[j] = cents[j] + noise, cents[j] - noise
        cents[c] /= np.linalg.norm(cents[c])
        cents[j] /= np.linalg.norm(cents[j])
        counts[c] = counts[j] / 2
        counts[j] -= counts[c]
    return cents.astype(np.float32), sizes, len(empty)


def train(
    x: np.ndarray,
    k: int,
    seed: int,
    max_iter: int = 25,
    tol: float = 1e-4,
    on_iter: Callable[[dict], None] | None = None,
    train_ef: int | None = None,
) -> tuple[np.ndarray, list[dict]]:
    """x: unit float32 rows. Returns (k, d) unit float32 centroids and the per-iteration history.
    train_ef: assign through an HNSW graph with this efSearch each iteration (None = exact); the final objective is
    always measured exactly."""
    if len(x) < k:
        raise ValueError(f"{len(x)} training points for k = {k}")
    rng = np.random.default_rng(seed)
    cents = x[np.sort(rng.choice(len(x), size=k, replace=False))].copy()
    hist: list[dict] = []
    prev, small = None, 0
    for it in range(1, max_iter + 1):
        t0 = time.time()
        sims, lab = _nearest(cents, x, train_ef)
        t1 = time.time()
        obj = float(sims.astype(np.float64).sum() / len(x))  # objective of the centroids entering this iteration
        cents, sizes, n_empty = _update(x, lab.astype(np.int64), k, rng)
        rel = None if prev is None else abs(obj - prev) / abs(prev)
        row = {
            "iter": it,
            "objective_mean_cos": obj,
            "rel_change": rel,
            "empty_reseeded": n_empty,
            "largest_share": float(sizes.max() / sizes.sum()),
            "assign_s": round(t1 - t0, 1),
            "s": round(time.time() - t0, 1),
        }
        hist.append(row)
        if on_iter:
            on_iter(row)
        small = small + 1 if rel is not None and rel < tol else 0
        prev = obj
        if small >= 2:
            break
    sims, lab = _nearest(cents, x)
    sizes = np.bincount(lab, minlength=k)
    hist.append(
        {
            "iter": "final",
            "objective_mean_cos": float(sims.astype(np.float64).sum() / len(x)),
            "empty": int((sizes == 0).sum()),
            "largest_share": float(sizes.max() / sizes.sum()),
        }
    )
    if on_iter:
        on_iter(hist[-1])
    return cents, hist
