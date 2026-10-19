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

import numpy as np

EPS = 1.0 / 1024  # FAISS's split perturbation


def unit_rows(v: np.ndarray) -> np.ndarray:
    from earthgrep_index.layerview import dequantise_rows

    f = dequantise_rows(v)
    f /= np.maximum(np.linalg.norm(f, axis=1, keepdims=True), 1e-12)
    return f


def _nearest(cents: np.ndarray, x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    import faiss

    index = faiss.IndexFlatIP(x.shape[1])
    index.add(np.ascontiguousarray(cents, np.float32))
    sims, lab = index.search(x, 1)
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
) -> tuple[np.ndarray, list[dict]]:
    """x: unit float32 rows. Returns (k, d) unit float32 centroids and the per-iteration history."""
    if len(x) < k:
        raise ValueError(f"{len(x)} training points for k = {k}")
    rng = np.random.default_rng(seed)
    cents = x[np.sort(rng.choice(len(x), size=k, replace=False))].copy()
    hist: list[dict] = []
    prev, small = None, 0
    for it in range(1, max_iter + 1):
        t0 = time.time()
        sims, lab = _nearest(cents, x)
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
