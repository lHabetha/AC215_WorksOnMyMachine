"""Speed, memory and real recall of one in-RAM first-pass layout + exact re-rank (PLAN Task 13).

    python -m bench40m.sweep --variant pca32-b4 --exact-run RUN --sim-run RUN [--level 40 --basis-level 40]
                             [--limit N | --tiles T ...] [--data-dir /mnt/data]

Per query: one first-pass search at C_max (its candidates' prefixes are the candidates for every smaller C, as the
search is a top-C), timing searches at C = 1 (pure scan; amendment A3: k = C_max minus k = 1 is the heap cost) and
C = 10k, rank -> cell mapping, and an exact re-rank of each prefix C = y*K, cold and warm. Then one batched search
of all queries at C = 10k. Run on an otherwise idle machine: the load average is recorded before and after.
"""

import argparse
import json
import os
import time
from collections.abc import Callable
from pathlib import Path

import faiss
import numba
import numpy as np

from bench40m import firstpass, layersel, rerank, runinfo
from bench40m.pca import basis_files, basis_for
from bench40m.simulate import VARIANTS
from earthgrep.config import Settings

KS = (100, 1_000, 10_000)
YS = (1, 2, 5, 10, 20, 50)
C_VALUES = sorted({y * k for k in KS for y in YS})
C_MAX = max(C_VALUES)


def recall_at(got_ids: np.ndarray, exact_ids: np.ndarray, k: int) -> float:
    return len(set(got_ids[:k].tolist()) & set(exact_ids[:k].tolist())) / k


def rss_mb() -> float:
    """Current resident set size (VmRSS on Linux; ru_maxrss elsewhere, an upper bound)."""
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024
    except OSError:
        pass
    import resource

    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20


def _timed[T](fn: Callable[..., T], *a: object) -> tuple[T, float]:
    t0 = time.perf_counter()
    out = fn(*a)
    return out, time.perf_counter() - t0


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--variant", required=True, choices=[v["name"] for v in VARIANTS])
    p.add_argument("--exact-run", required=True)
    p.add_argument("--sim-run", required=True, help="simulation run whose ranges.npz the codes use")
    p.add_argument("--data-dir", type=Path, default=Settings().data_dir)
    p.add_argument("--year", type=int, default=2024)
    p.add_argument("--level", type=int, default=40)
    p.add_argument("--basis-level", type=int, default=40, help="the PCA basis of this level (results/)")
    layersel.add_args(p)
    p.add_argument("--shards", type=int, default=12)
    p.add_argument("--threads", type=int, default=32, help="re-rank I/O threads")
    args = p.parse_args()
    var = next(v for v in VARIANTS if v["name"] == args.variant)
    layer = layersel.open_layer(args.data_dir / "layers" / str(args.year) / f"l{args.level}", args.limit, args.tiles)
    ex = dict(np.load(args.data_dir / "runs" / args.exact_run / "exact.npz"))
    if list(ex["tile_ids"]) != layer.tile_ids:
        raise ValueError("exact run was computed on other tiles than this layer")
    basis, _, bh = basis_for(*basis_files(args.basis_level, args.year))
    runinfo.check_run(args.data_dir, args.exact_run, args.level)
    runinfo.check_run(args.data_dir, args.sim_run, args.level, basis_hash=bh)  # its ranges are in this basis
    ranges = dict(np.load(args.data_dir / "runs" / args.sim_run / "ranges.npz"))
    params = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    run_id, run_dir = runinfo.start(params, args.data_dir, "sweep")
    load_before = os.getloadavg()
    t0 = time.time()
    vi = firstpass.valid_index_cached(
        layer, firstpass.valid_index_path(args.data_dir, args.level, layersel.subset_tag(args.limit, args.tiles))
    )
    t1 = time.time()
    rss0 = rss_mb()
    index = (
        firstpass.build_sign(layer)
        if var["basis"] == "sign"
        else firstpass.build_sq(layer, basis, var, ranges, args.shards)
    )
    t2 = time.time()
    rss1 = rss_mb()
    c_max = min(C_MAX, layer.n_valid)

    def first_pass(q: np.ndarray, c: int) -> tuple[np.ndarray, np.ndarray]:
        if var["basis"] == "sign":
            return firstpass.sign_search(index, q, c)
        return firstpass.search(index, firstpass.query_for(var, basis, q), c)

    # warm-up: numba JIT compile / cache load of the first pass, the bit select and the re-rank pool, untimed
    wr, _ = first_pass(ex["q"][0], 100)
    wt, wo = firstpass.rank_to_cell(vi, wr)
    rerank.rerank(layer, wt, wo, ex["q"][0], k=10, threads=args.threads, cold=False)
    if var["basis"] == "sign":
        code_bytes = int(index.nbytes)
    else:
        subs = [faiss.downcast_index(index.at(i)) for i in range(index.count())]
        code_bytes = int(sum(sub.sa_code_size() * sub.ntotal for sub in subs))
    rows = []
    for j, qid in enumerate(ex["query_ids"].tolist()):
        q = ex["q"][j]
        (_, _), t_scan = _timed(first_pass, q, 1)
        (_, _), t_10k = _timed(first_pass, q, min(10_000, c_max))
        (ranks, _), t_full = _timed(first_pass, q, c_max)
        per_c = {}
        for c in [c for c in C_VALUES if c <= len(ranks)]:
            # the C candidates are mapped to cells on their own: mapping all c_max ranks costs ~0.5 s at l40
            (tiles, offs), t_map = _timed(firstpass.rank_to_cell, vi, ranks[:c])
            out = {"map_s": round(t_map, 5)}
            for mode in ("cold", "warm"):
                ids, _, info = rerank.rerank(
                    layer,
                    tiles[:c],
                    offs[:c],
                    q,
                    k=max(k for k in KS if k <= c),
                    threads=args.threads,
                    cold=mode == "cold",
                )
                out[mode] = info
            out["recall"] = {str(k): recall_at(ids, ex["ids"][j], k) for k in KS if k <= c and c % k == 0}
            per_c[str(c)] = out
        rows.append(
            {
                "query_id": qid,
                "first_pass_s": {"c1": round(t_scan, 4), "c10000": round(t_10k, 4), f"c{c_max}": round(t_full, 4)},
                "per_c": per_c,
            }
        )
    q_all = ex["q"]
    if var["basis"] == "sign":
        batched = None
    else:
        qq = np.vstack([firstpass.query_for(var, basis, q) for q in q_all])
        tb = time.perf_counter()
        index.search(qq, min(10_000, c_max))
        batched = {
            "queries": len(qq),
            "c": min(10_000, c_max),
            "total_s": round(time.perf_counter() - tb, 3),
            "per_query_s": round((time.perf_counter() - tb) / len(qq), 4),
        }
    res = {
        "run_id": run_id,
        "variant": var,
        "exact_run": args.exact_run,
        "sim_run": args.sim_run,
        "basis_hash": bh,
        "n_valid": layer.n_valid,
        "valid_index_load_s": round(t1 - t0, 1),
        "build_s": round(t2 - t1, 1),
        # sign64 scans with numba's threads, the SQ variants with one FAISS thread per shard (BLAS/OpenMP pinned to 1)
        "first_pass_threads": numba.get_num_threads() if var["basis"] == "sign" else args.shards,
        "code_bytes": code_bytes,
        "rss_mb_before_build": round(rss0),
        "rss_mb_after_build": round(rss1),
        "load_avg_before": load_before,
        "load_avg_after": os.getloadavg(),
        "batched": batched,
        "queries": rows,
    }
    (run_dir / "sweep.json").write_text(json.dumps(res))
    runinfo.finish(run_dir, {"build_s": res["build_s"]}, basis_hash=bh)
    print(json.dumps({"run_id": run_id, "build_s": res["build_s"], "rss_gb": round((rss1 - rss0) / 1024, 1)}))


if __name__ == "__main__":
    main()
