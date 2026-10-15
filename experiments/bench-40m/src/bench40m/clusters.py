"""Phase F, Tasks F1-F2: spherical k-means centroids over the embeddings and the assignment of every valid cell to
its nearest centroids (PLAN, Phase F addendum). Clustering ignores geography: it groups cells by embedding only.

Assignment of 5.37 B cells by brute force against 16k+ centroids costs ~11 PFLOP (k = 16,384), so it goes
through an HNSW graph over the centroids (FAISS IndexHNSWFlat, inner product); agreement() measures how often HNSW
picks the same nearest centroid as brute force.

    python -m bench40m.clusters train --k 4096 16384 [--sample 20000000 --level 40] [--limit N | --tiles T ...]
    python -m bench40m.clusters assign --train-run RUN --k 16384 --ef-search 64 [--level 40] [--limit N | --tiles T ...]
"""

from collections import deque
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
from pathlib import Path

import faiss
import numba
import numpy as np

from bench40m.pca import sample_valid_rows
from earthgrep.aef import MASKED
from earthgrep_index.layerview import LayerView, dequantise_rows

CHUNK = 1 << 20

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


@numba.njit(cache=True)
def _scatter(a: np.ndarray, starts: np.ndarray, order: np.ndarray) -> None:
    nxt = starts.copy()
    for r in range(a.shape[0]):
        for m in range(a.shape[1]):
            c = a[r, m]
            order[nxt[c]] = r
            nxt[c] += 1


def cluster_order(assignments: np.ndarray, k: int, out: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Counting sort of valid-cell ranks by cluster: offsets (k+1,) int64 and order (n*m,) int64, each rank listed
    once per assigned cluster (m = assignments.shape[1]), ascending inside a cluster. `out` may be a memmap."""
    a = np.ascontiguousarray(assignments)  # one copy at most (a column of top2 is strided); ravel is then a view
    counts = np.bincount(a.ravel(), minlength=k).astype(np.int64)
    offsets = np.concatenate([[0], np.cumsum(counts)])
    order = np.empty(int(offsets[-1]), np.int64) if out is None else out
    _scatter(a, offsets[:-1].copy(), order)
    return offsets, order


def size_stats(offsets: np.ndarray) -> dict:
    sizes = np.diff(offsets)
    top = np.sort(sizes)[::-1][: max(1, len(sizes) // 100)]
    return {
        "clusters": len(sizes),
        "min": int(sizes.min()),
        "median": float(np.median(sizes)),
        "p99": float(np.percentile(sizes, 99)),
        "max": int(sizes.max()),
        "empty": int((sizes == 0).sum()),
        "share_in_largest_1pct": round(float(top.sum() / sizes.sum()), 4),
    }


def _sample(layer: LayerView, n: int, seed: int) -> np.ndarray:
    f = dequantise_rows(sample_valid_rows(layer, n, seed)[1])
    return (f / np.linalg.norm(f, axis=1, keepdims=True)).astype(np.float32)


def work_dir(data_dir: Path, level: int, k: int, subset: str | None = None) -> Path:
    """Assignments are large (172 GB at l40, k-independent) and slow to rebuild: one directory per level and k, and a
    separate one per tile subset of a smoke run (layersel.subset_tag)."""
    return Path(data_dir) / "work" / (f"clusters-l{level}-k{k}" + (f"-{subset}" if subset else ""))


def _prepared(layer: LayerView, chunk: int = CHUNK, depth: int = 4, threads: int = 4) -> Iterator[np.ndarray]:
    """Unit-length de-quantised valid rows of the layer, chunk by chunk in rank order. Up to `depth` chunks are
    prepared ahead in `threads` threads (numpy releases the GIL), so the HNSW search does not wait for one core to
    read and de-quantise the next chunk (a single assignment kept ~33 of 64 cores busy, 15 Oct 2026)."""
    specs = [(t, s) for t in range(len(layer.tiles)) for s in range(0, layer.tiles[t].n_cells, chunk)]

    def prep(spec: tuple[int, int]) -> np.ndarray:
        t, s = spec
        block = np.asarray(layer.vectors(t)[s : s + chunk])
        f = dequantise_rows(block[block[:, 0] != MASKED])
        return f / np.linalg.norm(f, axis=1, keepdims=True) if len(f) else f

    with ThreadPoolExecutor(threads) as pool:
        it = iter(specs)
        pending = deque(pool.submit(prep, spec) for spec in islice(it, depth))
        while pending:
            f = pending.popleft().result()
            nxt = next(it, None)
            if nxt is not None:
                pending.append(pool.submit(prep, nxt))
            if len(f):
                yield f


def assign_layer(
    layer: LayerView, data_dir: Path, train_run: str, ks: list[int], ef_search: int, subset: str | None = None
) -> dict:
    """Top-2 centroids of every valid cell (rank order) for each k in ONE pass over the layer (each chunk is read and
    de-quantised once, then searched in every k's HNSW index) -> work_dir()/top2.npy per k, then the cluster orders
    for variant (a) one cluster per cell and (b) both clusters: order-1.npy / order-2.npy with offsets, on the SSD."""
    import json
    import time

    indexes = {k: centroid_index(np.load(data_dir / "runs" / train_run / f"centroids-k{k}.npy"), ef_search) for k in ks}
    dirs = {k: work_dir(data_dir, layer.level_m, k, subset) for k in ks}
    top2 = {}
    for k in ks:
        dirs[k].mkdir(parents=True, exist_ok=True)
        top2[k] = np.lib.format.open_memmap(dirs[k] / "top2.npy", mode="w+", dtype=np.int32, shape=(layer.n_valid, 2))
    t0, pos = time.time(), 0
    for f in _prepared(layer):
        for k in ks:
            top2[k][pos : pos + len(f)], _ = assign(indexes[k], f, 2)
        pos += len(f)
    if pos != layer.n_valid:
        raise ValueError(f"assigned {pos} cells, the layer has {layer.n_valid}")
    t1 = time.time()
    res: dict = {
        "ks": ks,
        "train_run": train_run,
        "ef_search": ef_search,
        "assign_s": round(t1 - t0, 1),
        "cells_per_s": round(layer.n_valid / (t1 - t0)),
        "k": {},
    }
    for k in ks:
        top2[k].flush()
        t2, per_k = time.time(), {"variants": {}}
        for m in (1, 2):
            order = np.lib.format.open_memmap(
                dirs[k] / f"order-{m}.npy", mode="w+", dtype=np.int64, shape=(layer.n_valid * m,)
            )
            offsets, _ = cluster_order(np.asarray(top2[k][:, :m]), k, out=order)
            order.flush()
            np.save(dirs[k] / f"offsets-{m}.npy", offsets)
            per_k["variants"]["a" if m == 1 else "b"] = size_stats(offsets) | {"order_bytes": int(order.nbytes)}
        per_k["layout_s"] = round(time.time() - t2, 1)
        # record which centroids and layer it was built from (checked by fsweep)
        meta = {"train_run": train_run, "k": k, "level_m": layer.level_m, "n_valid": layer.n_valid}
        (dirs[k] / "assign-meta.json").write_text(json.dumps(meta))
        res["k"][str(k)] = per_k
    return res


def main() -> None:
    import argparse
    import json
    import time

    from bench40m import layersel, runinfo
    from earthgrep.config import Settings

    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("train", help="spherical k-means centroids on a random sample of valid cells")
    t.add_argument("--k", type=int, nargs="+", required=True)
    t.add_argument("--sample", type=int, default=20_000_000)
    t.add_argument("--niter", type=int, default=10)
    t.add_argument("--hnsw-from", type=int, default=65_536, help="train with HNSW assignment for k >= this")
    a = sub.add_parser("assign", help="the 2 nearest centroids of every valid cell, and the cluster-ordered layouts")
    a.add_argument("--train-run", required=True)
    a.add_argument("--k", type=int, nargs="+", required=True, help="several k are assigned in one pass")
    a.add_argument("--ef-search", type=int, required=True)
    for q in (t, a):  # shared options
        q.add_argument("--data-dir", type=Path, default=Settings().data_dir)
        q.add_argument("--year", type=int, default=2024)
        q.add_argument("--level", type=int, default=40)
        q.add_argument("--threads", type=int, default=12, help="FAISS OpenMP threads (bench40m pins BLAS to 1)")
        q.add_argument("--seed", type=int, default=0)
        layersel.add_args(q)
    args = p.parse_args()
    faiss.omp_set_num_threads(args.threads)
    layer = layersel.open_layer(args.data_dir / "layers" / str(args.year) / f"l{args.level}", args.limit, args.tiles)
    if args.cmd == "assign":
        runinfo.check_run(args.data_dir, args.train_run, args.level)
    params = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    run_id, run_dir = runinfo.start(params, args.data_dir, f"clusters-{args.cmd}")
    t0 = time.time()
    if args.cmd == "assign":
        subset = layersel.subset_tag(args.limit, args.tiles)
        out = assign_layer(layer, args.data_dir, args.train_run, args.k, args.ef_search, subset)
        (run_dir / "assign.json").write_text(json.dumps(out, indent=1))
        runinfo.finish(run_dir, {"total_s": round(time.time() - t0, 1)})
        print(json.dumps({"run_id": run_id} | {k: out[k] for k in ("ks", "assign_s", "cells_per_s")}))
        return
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
    print(json.dumps({"run_id": run_id, "k": args.k}))


if __name__ == "__main__":
    main()
