"""Showdown: airports and solar farms across the US, five search methods, accuracy and time (l40, one method per run).

    python -m bench40m.showdown --method M0 --tag TAG --seeds seeds/seeds-v3-demo.json --train-run RUN
                                [--sim-run RUN] [--tiles T ...] [--data-dir /mnt/data]

Methods (every list is the top K cells for K in KS, ranked by score, as internal ids):
- M0 exact: int8 score of all valid cells held in RAM (bench40m.baseline.int8_top), the reference.
- M3 clusters: the top x % of the k clusters by centroid score, exact int8 scores of their cells only (int8 rows and
  the cluster-ordered ranks order-1.npy in RAM).
- M1 / M2: FAISS PCA48 4-bit / 8-bit over all cells (bench40m.firstpass) -> exact re-rank of the top C = y * K
  candidates from the int8 layer (bench40m.rerank, warm page cache).
- M4: IVF over the same k clusters with PCA48 4-bit codes in cluster order (bench40m.ivf), nprobe in NPROBES,
  top-C first pass timed per C, then the same re-rank.
Timing: per (query, configuration, K) one untimed warm-up and REPS timed repeats (first pass, re-rank, total); the
one-time load/build and the in-RAM bytes per method are recorded separately. Threads: 32 for int8 scans (DRAM-bound
from ~16, results/phaseA-machinefit-*), 64 for 4/8-bit codes (decided 15 Oct). With --tiles (smoke runs) a query
keeps the seeds that lie in those tiles and is dropped if none does.
"""

import argparse
import json
import math
import os
import resource
import time
from collections.abc import Callable
from pathlib import Path

import faiss
import numba
import numpy as np

from bench40m import clusters, firstpass, ivf, layersel, rerank, runinfo
from bench40m.baseline import _score, int8_top
from bench40m.fsweep import check_assignment
from bench40m.machinefit import load_valid_rows
from bench40m.pca import basis_files, basis_for
from bench40m.seeds import load_seeds, query_vectors
from bench40m.simulate import RANGE_SAMPLE, VARIANTS, fit_variant_ranges
from earthgrep.config import Settings
from earthgrep_index.layerview import SCALE, LayerView

KS = (100, 1_000, 10_000)
YS = (10, 100)  # C = y * K
X_PCT = (0.1, 0.4, 1.5)
NPROBES = (16, 64, 256)
REPS = 3
INT8_THREADS = 32
CODE_THREADS = 64
VARIANT = {v["name"]: v for v in VARIANTS}
METHODS = ("M0", "M1", "M2", "M3", "M4")


def threads(n: int) -> int:
    """n numba threads, at most what this machine has (the Mac smoke runs have fewer than 32)."""
    return min(n, numba.config.NUMBA_NUM_THREADS)


def timed[T](fn: Callable[[], T], reps: int = REPS) -> tuple[T, list[float]]:
    """One untimed warm-up call (compilation, page cache), then `reps` timed calls; the last result is returned."""
    out = fn()
    secs = []
    for _ in range(reps):
        t0 = time.perf_counter()
        out = fn()
        secs.append(round(time.perf_counter() - t0, 5))
    return out, secs


def restrict_seeds(seeds: dict, inside: set[str]) -> dict:
    """Smoke runs on a few tiles: keep the seeds inside them; a query keeps its inside seeds or is dropped."""
    queries = []
    for q in seeds["queries"]:
        ids = [s for s in q["seed_ids"] if s in inside]
        if ids:
            queries.append(q | {"seed_ids": ids})
    if not queries:
        raise ValueError("no query has a seed inside the given tiles")
    return seeds | {"seeds": [s for s in seeds["seeds"] if s["seed_id"] in inside], "queries": queries}


@numba.njit(parallel=True, fastmath=True, cache=True)
def _scores_at(rows: np.ndarray, ranks: np.ndarray, qs: np.ndarray) -> np.ndarray:
    out = np.empty(len(ranks), np.float32)
    for i in numba.prange(len(ranks)):
        out[i] = _score(rows, ranks[i], qs)
    return out


def cluster_subset_top(
    rows: np.ndarray,
    order: np.ndarray,
    offsets: np.ndarray,
    cents: np.ndarray,
    q: np.ndarray,
    qs: np.ndarray,
    n_clusters: int,
    k: int,
) -> tuple[np.ndarray, np.ndarray]:
    """M3: exact top-k (ranks, scores; score descending, rank ascending) over the cells of the n_clusters clusters
    whose centroids score highest."""
    cs = cents @ q
    best = np.argpartition(-cs, n_clusters - 1)[:n_clusters] if n_clusters < len(cs) else np.arange(len(cs))
    cand = np.concatenate([order[offsets[c] : offsets[c + 1]] for c in best])
    s = _scores_at(rows, cand, qs)
    k = min(k, len(cand))
    top = np.argpartition(-s, k - 1)[:k]
    top = top[np.lexsort((cand[top], -s[top]))]
    return cand[top], s[top]


def to_ids(vi: dict, ranks: np.ndarray) -> np.ndarray:
    tiles, offs = firstpass.rank_to_cell(vi, ranks)
    return (tiles.astype(np.int64) << 32) | offs.astype(np.int64)


def method_dir(data_dir: Path, tag: str) -> Path:
    return Path(data_dir) / "work" / f"showdown-{tag}"


def method_runs(data_dir: Path, tag: str) -> dict[str, Path]:
    """Finished method runs of a tag: METHOD.run holds the run id (written last, only on success)."""
    d = method_dir(data_dir, tag)
    return {p.stem: Path(data_dir) / "runs" / p.read_text().strip() for p in sorted(d.glob("M*.run"))}


def load_method(run_dir: Path) -> dict:
    z = np.load(run_dir / "lists.npz")
    keys = sorted({k.split("#", 1)[1] for k in z.files})
    meta = json.loads((run_dir / "showdown.json").read_text())
    return {"run_id": run_dir.name, "meta": meta, "lists": {k: (z[f"ids#{k}"], z[f"scores#{k}"]) for k in keys}}


def _peak_rss_gb() -> float:
    """Peak resident set (Linux VmHWM; ru_maxrss elsewhere). Includes file-backed pages of memory-mapped tiles."""
    status = Path("/proc/self/status")
    if status.exists():
        for line in status.read_text().splitlines():
            if line.startswith("VmHWM:"):
                return round(int(line.split()[1]) / 1024**2, 1)
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024**3, 1)  # bytes on macOS


class Run:
    """Lists and timing records of one method run, saved after every block of work (save), so a step that hits its
    timeout still leaves what it measured: showdown.json says "complete": false until the method finished."""

    def __init__(self, run_dir: Path, meta: dict) -> None:
        self.run_dir, self.meta = Path(run_dir), meta
        self.info: dict = {}  # load/build times, resident bytes, threads: filled in by the method
        self.lists: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        self.records: list[dict] = []

    def save(self, complete: bool = False) -> None:
        """Write lists.npz and showdown.json, each through a temporary file and a rename (never half-written)."""
        tmp = self.run_dir / "lists.tmp.npz"
        np.savez(
            tmp,
            **{f"ids#{k}": v[0] for k, v in self.lists.items()},
            **{f"scores#{k}": v[1] for k, v in self.lists.items()},
        )
        tmp.replace(self.run_dir / "lists.npz")
        meta = self.meta | {
            "complete": complete,
            "load_avg": os.getloadavg(),
            "peak_rss_gb": _peak_rss_gb(),
            **self.info,
            "records": self.records,
        }
        tmp = self.run_dir / "showdown.tmp.json"
        tmp.write_text(json.dumps(meta))
        tmp.replace(self.run_dir / "showdown.json")

    def add(
        self,
        qid: str,
        config: str,
        k: int,
        c: int,
        ids: np.ndarray,
        scores: np.ndarray,
        first: list[float],
        second: list[float],
    ) -> None:
        self.lists[f"{qid}|{config}|{k}"] = (ids, np.asarray(scores, np.float32))
        total = [a + b for a, b in zip(first, second, strict=True)]
        self.records.append(
            {
                "query": qid,
                "config": config,
                "k": k,
                "c": c,
                "first_pass_s": first,
                "rerank_s": second,
                "total_s": total,
                "median_total_s": float(np.median(total)),
            }
        )


def rerank_top(layer: LayerView, vi: dict, ranks: np.ndarray, q: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    tiles, offs = firstpass.rank_to_cell(vi, ranks)
    ids, scores, _ = rerank.rerank(layer, tiles, offs, q, k=k, threads=INT8_THREADS, cold=False)
    return ids, scores


def run_m0(ctx: dict, run: Run) -> None:
    t0 = time.time()
    rows = load_valid_rows(ctx["layer"], INT8_THREADS)
    numba.set_num_threads(threads(INT8_THREADS))
    buf = np.zeros(len(rows), np.float32)
    run.info |= {
        "load_s": round(time.time() - t0, 1),
        "resident_bytes": int(rows.nbytes + buf.nbytes),
        "threads": threads(INT8_THREADS),
    }
    for qid, q in zip(ctx["qids"], ctx["Q"], strict=True):
        qs = (q * SCALE).astype(np.float32)
        for k in KS:
            (ranks, scores), secs = timed(lambda qs=qs, k=k: int8_top(rows, qs, k, scores=buf))
            run.add(qid, "exact", k, k, to_ids(ctx["vi"], ranks), scores, secs, [0.0] * REPS)
        run.save()


def run_m3(ctx: dict, run: Run) -> None:
    a = ctx["args"]
    work = clusters.work_dir(a.data_dir, a.level, a.k, ctx["subset"])
    t0 = time.time()
    rows = load_valid_rows(ctx["layer"], INT8_THREADS)
    order = np.load(work / "order-1.npy")  # in RAM: the subset's cells are read in the timed path
    offsets = np.load(work / "offsets-1.npy")
    cents = np.load(a.data_dir / "runs" / a.train_run / f"centroids-k{a.k}.npy").astype(np.float32)
    numba.set_num_threads(threads(INT8_THREADS))
    run.info |= {
        "load_s": round(time.time() - t0, 1),
        "resident_bytes": int(rows.nbytes + order.nbytes + cents.nbytes),
        "threads": threads(INT8_THREADS),
        "clusters_scanned": {str(x): max(1, math.ceil(x / 100 * a.k)) for x in X_PCT},
    }
    for x in X_PCT:
        n_c = max(1, math.ceil(x / 100 * a.k))
        for qid, q in zip(ctx["qids"], ctx["Q"], strict=True):
            qs = (q * SCALE).astype(np.float32)
            for k in KS:
                (ranks, scores), secs = timed(
                    lambda q=q, qs=qs, k=k, n_c=n_c: cluster_subset_top(rows, order, offsets, cents, q, qs, n_c, k)
                )
                run.add(qid, f"x{x}", k, k, to_ids(ctx["vi"], ranks), scores, secs, [0.0] * REPS)
        run.save()


def run_sq(ctx: dict, run: Run, var: dict) -> None:
    t0 = time.time()
    index = firstpass.build_sq(ctx["layer"], ctx["basis"], var, ctx["ranges"], CODE_THREADS)
    subs = [faiss.downcast_index(index.at(i)) for i in range(index.count())]
    run.info |= {
        "build_s": round(time.time() - t0, 1),
        "resident_bytes": int(sum(sub.sa_code_size() * sub.ntotal for sub in subs)),
        "shards": CODE_THREADS,  # FAISS IndexShards, one thread each (as in the Phase E sweeps)
        "variant": var,
    }
    for qid, q in zip(ctx["qids"], ctx["Q"], strict=True):
        qq = firstpass.query_for(var, ctx["basis"], q)
        for k in KS:
            for y in YS:
                c = min(y * k, ctx["layer"].n_valid)
                (ranks, _), first = timed(lambda qq=qq, c=c: firstpass.search(index, qq, c))
                (ids, scores), second = timed(
                    lambda ranks=ranks, q=q, k=k: rerank_top(ctx["layer"], ctx["vi"], ranks, q, k)
                )
                run.add(qid, f"y{y}", k, c, ids, scores, first, second)
        run.save()


def run_m4(ctx: dict, run: Run) -> None:
    a = ctx["args"]
    var = VARIANT["pca48-b4"]
    work = clusters.work_dir(a.data_dir, a.level, a.k, ctx["subset"])
    cents = np.load(a.data_dir / "runs" / a.train_run / f"centroids-k{a.k}.npy")
    top2 = np.load(work / "top2.npy", mmap_mode="r")[:, :1]
    offsets = np.load(work / "offsets-1.npy")
    numba.set_num_threads(threads(CODE_THREADS))
    index = ivf.build_ivf(ctx["layer"], var, ctx["basis"], ctx["ranges"], cents, top2, offsets, work / "order-1.npy")
    run.info |= {
        "build_s": index["build_s"],
        "bound_s": index["bound_s"],
        "threads": threads(CODE_THREADS),
        "resident_bytes": int(index["codes"].nbytes + index["centroids"].nbytes),
        "variant": var,
    }
    for nprobe in NPROBES:
        for qid, q in zip(ctx["qids"], ctx["Q"], strict=True):
            for k in KS:
                for y in YS:
                    c = min(y * k, ctx["layer"].n_valid)
                    (ranks, _, _), first = timed(lambda q=q, c=c, n=nprobe: ivf.ivf_search(index, q, n, c))
                    (ids, scores), second = timed(
                        lambda ranks=ranks, q=q, k=k: rerank_top(ctx["layer"], ctx["vi"], ranks, q, k)
                    )
                    # C as delivered: the probed clusters can hold fewer than y*K cells
                    run.add(qid, f"n{nprobe}-y{y}", k, len(ranks), ids, scores, first, second)
            run.save()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--method", required=True, choices=METHODS)
    p.add_argument("--tag", required=True, help="names the set of method runs that one evaluation compares")
    p.add_argument("--seeds", type=Path, required=True)
    p.add_argument("--train-run", required=True, help="k-means run with centroids-k{k}.npy (M3, M4)")
    p.add_argument("--k", type=int, default=16384)
    p.add_argument("--sim-run", help="simulation run whose ranges.npz the codes use (M1, M2, M4); else fitted")
    p.add_argument("--data-dir", type=Path, default=Settings().data_dir)
    p.add_argument("--year", type=int, default=2024)
    p.add_argument("--level", type=int, default=40)
    p.add_argument("--tiles", nargs="+", help="only these tiles (smoke runs)")
    args = p.parse_args()
    layer = layersel.open_layer(args.data_dir / "layers" / str(args.year) / f"l{args.level}", None, args.tiles)
    seeds = load_seeds(args.seeds)
    if args.tiles:
        inside = set()
        for s in seeds["seeds"]:
            try:
                layer.locate(s["lat"], s["lon"])
                inside.add(s["seed_id"])
            except ValueError:
                continue
        seeds = restrict_seeds(seeds, inside)
    qids, Q = query_vectors(seeds, layer)
    runinfo.check_run(args.data_dir, args.train_run, args.level)
    basis, _, bh = basis_for(*basis_files(args.level, args.year))
    params = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()} | {"queries": qids}
    run_id, run_dir = runinfo.start(params, args.data_dir, f"showdown-{args.method}")
    subset = layersel.subset_tag(None, args.tiles)
    vi = firstpass.valid_index_cached(layer, firstpass.valid_index_path(args.data_dir, args.level, subset))
    if args.method in ("M3", "M4"):
        check_assignment(
            clusters.work_dir(args.data_dir, args.level, args.k, subset),
            args.train_run,
            args.k,
            layer.n_valid,
            args.level,
        )
    ranges = None
    if args.method in ("M1", "M2", "M4"):
        if args.sim_run:
            runinfo.check_run(args.data_dir, args.sim_run, args.level, basis_hash=bh)
            ranges = dict(np.load(args.data_dir / "runs" / args.sim_run / "ranges.npz"))
        else:
            ranges = fit_variant_ranges(layer, basis, min(RANGE_SAMPLE, layer.n_valid // 2), 0)
    ctx = {
        "args": args,
        "layer": layer,
        "vi": vi,
        "qids": qids,
        "Q": Q,
        "basis": basis,
        "ranges": ranges,
        "subset": subset,
    }
    meta = {"run_id": run_id, "method": args.method, "tag": args.tag, "n_valid": layer.n_valid, "basis_hash": bh}
    run = Run(run_dir, meta | {"reps": REPS})
    t0 = time.time()
    if args.method == "M0":
        run_m0(ctx, run)
    elif args.method == "M3":
        run_m3(ctx, run)
    elif args.method in ("M1", "M2"):
        run_sq(ctx, run, VARIANT["pca48-b4" if args.method == "M1" else "pca48-b8"])
    else:
        run_m4(ctx, run)
    run.save(complete=True)
    runinfo.finish(run_dir, {"method_s": round(time.time() - t0, 1)}, basis_hash=bh)
    method_dir(args.data_dir, args.tag).mkdir(parents=True, exist_ok=True)
    (method_dir(args.data_dir, args.tag) / f"{args.method}.run").write_text(run_id)
    print(json.dumps({"run_id": run_id, "method": args.method, "lists": len(run.lists)}))


if __name__ == "__main__":
    main()
