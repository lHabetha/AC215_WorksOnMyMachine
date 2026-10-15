"""Phase F, Tasks F1-F2: spherical k-means centroids over the embeddings and the assignment of every valid cell to
its nearest centroids (PLAN, Phase F addendum). Clustering ignores geography: it groups cells by embedding only.

Assignment of 5.37 B cells by brute force against 16k+ centroids costs ~11 PFLOP (k = 16,384), so it goes
through an HNSW graph over the centroids (FAISS IndexHNSWFlat, inner product); agreement() measures how often HNSW
picks the same nearest centroid as brute force.
"""

import faiss
import numpy as np

from bench40m.pca import random_valid_cells
from earthgrep_index.layerview import LayerView, dequantise_rows

HNSW_M = 32


def train_centroids(x: np.ndarray, k: int, niter: int, seed: int, hnsw: bool) -> np.ndarray:
    """(k, d) unit centroids of spherical k-means on unit rows x (inner product). hnsw: assign each iteration through
    an HNSW graph instead of brute force (needed for k >= 65,536 on tens of millions of points)."""
    d = x.shape[1]
    clus = faiss.Clustering(d, k)
    clus.niter, clus.seed, clus.spherical = niter, seed, True
    clus.max_points_per_centroid = x.shape[0] // k + 1  # use the whole sample: no FAISS subsampling
    if hnsw:
        index = faiss.IndexHNSWFlat(d, HNSW_M, faiss.METRIC_INNER_PRODUCT)
        index.hnsw.efSearch = 64
    else:
        index = faiss.IndexFlatIP(d)
    clus.train(np.ascontiguousarray(x, np.float32), index)
    return faiss.vector_to_array(clus.centroids).reshape(k, d).astype(np.float32)


def centroid_index(centroids: np.ndarray, ef_search: int) -> faiss.IndexHNSWFlat:
    index = faiss.IndexHNSWFlat(centroids.shape[1], HNSW_M, faiss.METRIC_INNER_PRODUCT)
    index.hnsw.efConstruction = 200
    index.add(np.ascontiguousarray(centroids, np.float32))
    index.hnsw.efSearch = ef_search
    return index


def assign(index: faiss.Index, x: np.ndarray, n_nearest: int) -> tuple[np.ndarray, np.ndarray]:
    """(ids int32, scores float32) of the n nearest centroids of each row, best first."""
    scores, ids = index.search(np.ascontiguousarray(x, np.float32), n_nearest)
    if (ids < 0).any():
        raise ValueError("HNSW returned fewer neighbours than asked; raise efSearch")
    return ids.astype(np.int32), scores


def agreement(index: faiss.Index, centroids: np.ndarray, x: np.ndarray) -> float:
    """Share of rows whose HNSW nearest centroid equals the brute-force nearest one."""
    ids, _ = assign(index, x, 1)
    return float((ids[:, 0] == (np.ascontiguousarray(x, np.float32) @ centroids.T).argmax(1)).mean())


def _sample(layer: LayerView, n: int, seed: int) -> np.ndarray:
    f = dequantise_rows(layer.gather(random_valid_cells(layer, n, seed)))
    return (f / np.linalg.norm(f, axis=1, keepdims=True)).astype(np.float32)


def main() -> None:
    import argparse
    import json
    import time
    from pathlib import Path

    from bench40m import runinfo
    from earthgrep.config import Settings

    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("train", help="spherical k-means centroids on a random sample of valid cells")
    t.add_argument("--k", type=int, nargs="+", required=True)
    t.add_argument("--sample", type=int, default=20_000_000)
    t.add_argument("--niter", type=int, default=10)
    t.add_argument("--hnsw-from", type=int, default=65_536, help="train with HNSW assignment for k >= this")
    for q in (t,):  # shared options (assign gets the same ones)
        q.add_argument("--data-dir", type=Path, default=Settings().data_dir)
        q.add_argument("--year", type=int, default=2024)
        q.add_argument("--level", type=int, default=40)
        q.add_argument("--threads", type=int, default=12, help="FAISS OpenMP threads (bench40m pins BLAS to 1)")
        q.add_argument("--seed", type=int, default=0)
    args = p.parse_args()
    faiss.omp_set_num_threads(args.threads)
    layer = LayerView(args.data_dir / "layers" / str(args.year) / f"l{args.level}")
    params = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    run_id, run_dir = runinfo.start(params, args.data_dir, f"clusters-{args.cmd}")
    t0 = time.time()
    x = _sample(layer, args.sample, args.seed)
    held_out = _sample(layer, 100_000, args.seed + 1)
    out = {"run_id": run_id, "sample": len(x), "sample_s": round(time.time() - t0, 1), "k": {}}
    for k in args.k:
        t1 = time.time()
        cents = train_centroids(x, k, args.niter, args.seed, hnsw=k >= args.hnsw_from)
        t2 = time.time()
        np.save(run_dir / f"centroids-k{k}.npy", cents)
        res = {"train_s": round(t2 - t1, 1), "hnsw_training": k >= args.hnsw_from, "assign_probe": {}}
        for ef in (16, 32, 64, 128):
            index = centroid_index(cents, ef)
            t3 = time.time()
            assign(index, held_out, 2)
            secs = time.time() - t3
            res["assign_probe"][str(ef)] = {
                "agreement_top1": round(agreement(index, cents, held_out), 4),
                "cells_per_s": round(len(held_out) / secs),
                "projected_full_h": round(layer.n_valid / (len(held_out) / secs) / 3600, 2),
            }
        out["k"][str(k)] = res
        (run_dir / "train.json").write_text(json.dumps(out, indent=1))
        print(json.dumps({"k": k} | res))
    runinfo.finish(run_dir, {"total_s": round(time.time() - t0, 1)})


if __name__ == "__main__":
    main()
