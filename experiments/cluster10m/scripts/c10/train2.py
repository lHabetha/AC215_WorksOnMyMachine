"""v2 training: spherical k-means with explicit iterations, warm-started from the v1 (early) centroids.

    python -m c10.train2 --k 65536 --init V1/centroids-k65536.npy --out DIR [--sub IDX.npy]

Why: in v1, FAISS summed its objective in float32; with 100M points of cosine ~0.96 the sum stuck at 2^24 =
16,777,216, FAISS read that as "objective did not change" and stopped after 3 iterations (5 at k = 131,072).
Here each iteration (1) assigns every training point to its nearest centroid through an HNSW graph over the current
centroids (efSearch TRAIN_EF, as in v1), (2) recomputes each centroid as the normalised sum of its points
(accumulated in float64), (3) re-seeds empty clusters by splitting the largest (FAISS's rule: copy the largest
centroid, perturb the two copies in opposite directions, halve its count), and (4) measures quality as the mean
cosine of the 1M check points (the same draw as v1) to their nearest centroid (HNSW ef 128), in float64.
Stop: relative change of that mean cosine < TOL in 2 consecutive iterations, or MAX_ITER iterations.
Logged per iteration: check mean cosine, training mean cosine (float64), empty clusters re-seeded, largest
cluster's share of the training points, Gini of the cluster sizes, seconds.
"""

import argparse
import os
import time
from pathlib import Path

import faiss
import numba
import numpy as np

from c10.common import DATA, log, write_json
from c10.train import hnsw, unit_rows

TRAIN_EF = 32
CHECK_EF = 128
TOL = 1e-4
MAX_ITER = 50
EPS = 1.0 / 1024  # FAISS's split perturbation


@numba.njit(parallel=True, cache=True)
def _sums(x: np.ndarray, lab: np.ndarray, k: int, nthreads: int) -> np.ndarray:
    n, d = x.shape
    acc = np.zeros((nthreads, k, d), np.float64)
    step = (n + nthreads - 1) // nthreads
    for t in numba.prange(nthreads):
        for i in range(t * step, min(n, (t + 1) * step)):
            c = lab[i]
            for j in range(d):
                acc[t, c, j] += x[i, j]
    out = np.zeros((k, d), np.float64)
    for t in range(nthreads):
        out += acc[t]
    return out


def update(x: np.ndarray, lab: np.ndarray, k: int, rng: np.random.Generator, nthreads: int) -> tuple:
    """New unit centroids, cluster sizes (before re-seeding) and the number of empty clusters re-seeded."""
    sums = _sums(x, lab, k, nthreads)
    counts = np.bincount(lab, minlength=k).astype(np.float64)
    cents = sums / np.maximum(np.linalg.norm(sums, axis=1, keepdims=True), 1e-30)
    sizes = counts.copy()
    empty = np.flatnonzero(counts == 0)
    for c in empty:
        j = int(np.argmax(counts))
        noise = rng.normal(size=cents.shape[1]) * EPS
        cents[c] = cents[j] + noise
        cents[j] = cents[j] - noise
        cents[c] /= np.linalg.norm(cents[c])
        cents[j] /= np.linalg.norm(cents[j])
        counts[c] = counts[j] / 2
        counts[j] -= counts[c]
    return cents.astype(np.float32), sizes, len(empty)


def gini(sizes: np.ndarray) -> float:
    s = np.sort(sizes)
    n = len(s)
    return float((2 * np.arange(1, n + 1) - n - 1) @ s / (n * s.sum()))


def nearest(cents: np.ndarray, x: np.ndarray, ef: int) -> tuple[np.ndarray, np.ndarray]:
    sims, lab = hnsw(cents, ef).search(x, 1)
    return sims[:, 0], lab[:, 0]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--k", type=int, required=True)
    p.add_argument("--init", type=Path, required=True, help="v1 centroids (warm start)")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--sub", type=Path)
    p.add_argument("--seed", type=int, default=1234)
    p.add_argument("--max-iter", type=int, default=MAX_ITER, help="smoke runs only")
    args = p.parse_args()
    nthreads = os.cpu_count()
    faiss.omp_set_num_threads(nthreads)
    args.out.mkdir(parents=True, exist_ok=True)
    v8 = np.load(DATA / "sample" / "sample-int8.npy", mmap_mode="r")
    check = np.sort(np.random.default_rng(args.seed).choice(len(v8), size=1_000_000, replace=False))  # v1's draw
    x = unit_rows(np.asarray(v8[np.load(args.sub)]) if args.sub else np.asarray(v8))
    xc = unit_rows(np.asarray(v8[check]))
    cents = np.load(args.init).astype(np.float32)
    if cents.shape != (args.k, 64):
        raise ValueError(f"init centroids {cents.shape}, expected ({args.k}, 64)")
    rng = np.random.default_rng(args.seed + 1)
    s0, _ = nearest(cents, xc, CHECK_EF)
    prev = float(s0.astype(np.float64).mean())
    iters = [{"iter": 0, "check_mean_cos": prev, "note": "v1 centroids (warm start)"}]
    log("start", n=len(x), k=args.k, check_mean_cos=prev)
    small = 0
    t_all = time.time()
    for it in range(1, args.max_iter + 1):
        t0 = time.time()
        sims, lab = nearest(cents, x, TRAIN_EF)
        t1 = time.time()
        cents, sizes, n_empty = update(x, lab.astype(np.int64), args.k, rng, nthreads)
        sc, _ = nearest(cents, xc, CHECK_EF)
        cur = float(sc.astype(np.float64).mean())
        rel = abs(cur - prev) / abs(prev)
        row = {
            "iter": it,
            "check_mean_cos": cur,
            "rel_change": rel,
            "train_mean_cos": float(sims.astype(np.float64).mean()),  # before this update, as k-means objectives are
            "empty_reseeded": n_empty,
            "largest_share": float(sizes.max() / sizes.sum()),
            "gini": round(gini(sizes), 5),
            "search_s": round(t1 - t0, 1),
            "s": round(time.time() - t0, 1),
        }
        iters.append(row)
        log("iter", **row)
        np.save(args.out / f"centroids-k{args.k}.npy", cents)  # latest, so a timeout still leaves usable centroids
        write_json(args.out / "train.json", {"k": args.k, "n": len(x), "iterations": iters, "done": False})
        prev = cur
        small = small + 1 if rel < TOL else 0
        if small >= 2:
            break
    sc, lab_c = nearest(cents, xc, CHECK_EF)
    flat = faiss.IndexFlatIP(64)
    flat.add(cents)
    _, exact = flat.search(xc, 1)
    _, lab = nearest(cents, x, CHECK_EF)
    sizes = np.bincount(lab, minlength=args.k)
    np.save(args.out / f"sizes-k{args.k}.npy", sizes)
    res = {
        "k": args.k,
        "n": len(x),
        "init": str(args.init),
        "iterations_run": len(iters) - 1,
        "stopped": "converged" if small >= 2 else "max_iter",
        "tol": TOL,
        "max_iter": args.max_iter,
        "train_ef": TRAIN_EF,
        "train_s": round(time.time() - t_all, 1),
        "check_mean_cos_final": float(sc.astype(np.float64).mean()),
        "check_hnsw128_agreement_with_brute": round(float((lab_c == exact[:, 0]).mean()), 5),
        "empty_clusters_final": int((sizes == 0).sum()),
        "largest_share_final": float(sizes.max() / sizes.sum()),
        "gini_final": round(gini(sizes), 5),
        "iterations": iters,
        "done": True,
    }
    write_json(args.out / "train.json", res)
    log("done", **{k: v for k, v in res.items() if k != "iterations"})


if __name__ == "__main__":
    main()
