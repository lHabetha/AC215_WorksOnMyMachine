"""Step 2/5/6: spherical k-means (FAISS) on the 10 m sample, every sample point used.

    python -m c10.train --k 65536 --niter 25 [--sub DATA/sample/sub-25000000.npy] --out DIR

FAISS subsamples to max_points_per_centroid x k (default 256); it is set to n // k + 1, so n <= k x max and all n
points are used (FAISS's own "Clustering N points" line is in the step log; train.json records n and the setting). Deviation from a brute-force assignment step: with
inner dimension 64 the k = 65,536 brute-force step is memory-bound (step 0: ~40k points/s, ~41 min per iteration
on 100M points), so each iteration assigns through an HNSW graph over the current centroids (as
bench40m.clusters.train_centroids does for k >= 65,536); the agreement of HNSW with brute force on the final
centroids is measured on 1M points drawn from the full 100M sample (the same draw for every run).
Outputs: centroids-k{k}.npy (float32, unit rows), train.json (per-iteration objective and time, points used,
agreement), sizes-k{k}.npy (cluster sizes over the training points, exact assignment by HNSW ef 128).
"""

import argparse
import os
import time
from pathlib import Path

import faiss
import numpy as np

from c10.common import DATA, log, write_json

HNSW_M = 32


def unit_rows(v8: np.ndarray, chunk: int = 1 << 22) -> np.ndarray:
    """int8 (n, 64) -> float32 unit rows (README de-quantisation, then re-normalised)."""
    out = np.empty(v8.shape, np.float32)
    for i in range(0, len(v8), chunk):
        a = v8[i : i + chunk].astype(np.float32)
        f = (a / 127.5) ** 2 * np.sign(a)
        out[i : i + chunk] = f / np.linalg.norm(f, axis=1, keepdims=True)
    return out


def hnsw(centroids: np.ndarray, ef: int) -> faiss.IndexHNSWFlat:
    index = faiss.IndexHNSWFlat(centroids.shape[1], HNSW_M, faiss.METRIC_INNER_PRODUCT)
    index.hnsw.efConstruction = 200
    index.add(np.ascontiguousarray(centroids, np.float32))
    index.hnsw.efSearch = ef
    return index


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--k", type=int, required=True)
    p.add_argument("--niter", type=int, default=25)
    p.add_argument("--ef", type=int, default=32, help="HNSW efSearch of the assignment step during training")
    p.add_argument("--sub", type=Path, help="indices of a sub-sample (step 6)")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--seed", type=int, default=1234)
    args = p.parse_args()
    faiss.omp_set_num_threads(os.cpu_count())
    args.out.mkdir(parents=True, exist_ok=True)
    v8 = np.load(DATA / "sample" / "sample-int8.npy", mmap_mode="r")
    rng = np.random.default_rng(args.seed)
    if args.sub is not None:
        idx = np.load(args.sub)
    else:
        idx = np.arange(len(v8))
    check = np.sort(rng.choice(len(v8), size=1_000_000, replace=False))  # same draw in every run
    t0 = time.time()
    x = unit_rows(np.asarray(v8[idx]) if args.sub is not None else np.asarray(v8))
    xh = unit_rows(np.asarray(v8[check]))
    log("loaded", n=len(x), s=round(time.time() - t0, 1))
    clus = faiss.Clustering(64, args.k)
    clus.niter, clus.seed, clus.spherical, clus.verbose = args.niter, args.seed, True, True
    clus.max_points_per_centroid = len(x) // args.k + 1
    index = faiss.IndexHNSWFlat(64, HNSW_M, faiss.METRIC_INNER_PRODUCT)
    index.hnsw.efSearch = args.ef
    index.hnsw.efConstruction = 40  # rebuilt every iteration: cheap construction is enough for the assignment step
    t1 = time.time()
    clus.train(x, index)  # verbose: FAISS's progress goes to the step log
    train_s = time.time() - t1
    stats = clus.iteration_stats
    iters = [
        {"obj": stats.at(i).obj, "time_s": round(stats.at(i).time, 1), "imbalance": round(stats.at(i).imbalance_factor, 4)}
        for i in range(stats.size())
    ]
    cents = faiss.vector_to_array(clus.centroids).reshape(args.k, 64).astype(np.float32)
    np.save(args.out / f"centroids-k{args.k}.npy", cents)
    log("trained", s=round(train_s))
    # quality check on the 1M check points: HNSW (ef 16/32/128) against brute force
    t2 = time.time()
    flat = faiss.IndexFlatIP(64)
    flat.add(cents)
    d_exact, i_exact = flat.search(xh, 1)
    brute_s = time.time() - t2
    agree = {}
    for ef in (16, 32, 128):
        ix = hnsw(cents, ef)
        t3 = time.time()
        _, i_h = ix.search(xh, 1)
        agree[str(ef)] = {
            "agreement_top1": round(float((i_h[:, 0] == i_exact[:, 0]).mean()), 5),
            "points_per_s": round(len(xh) / (time.time() - t3)),
        }
    # cluster sizes over the training points (HNSW ef 128)
    ix = hnsw(cents, 128)
    t4 = time.time()
    _, lab = ix.search(x, 1)
    sizes = np.bincount(lab[:, 0], minlength=args.k)
    np.save(args.out / f"sizes-k{args.k}.npy", sizes)
    res = {
        "k": args.k,
        "n": len(x),
        "max_points_per_centroid": clus.max_points_per_centroid,
        "all_points_used": len(x) <= args.k * clus.max_points_per_centroid,
        "niter": args.niter,
        "train_ef": args.ef,
        "train_s": round(train_s, 1),
        "iterations": iters,
        "rel_obj_change_last": round((iters[-1]["obj"] - iters[-2]["obj"]) / abs(iters[-2]["obj"]), 6)
        if len(iters) > 1
        else None,
        "check1m_mean_cos_exact": round(float(d_exact.mean()), 5),
        "check1m_brute_points_per_s": round(len(xh) / brute_s),
        "check1m_hnsw": agree,
        "sizes_label_s": round(time.time() - t4, 1),
        "empty_clusters": int((sizes == 0).sum()),
    }
    write_json(args.out / "train.json", res)
    log("done", **{k: v for k, v in res.items() if k != "iterations"})


if __name__ == "__main__":
    main()
