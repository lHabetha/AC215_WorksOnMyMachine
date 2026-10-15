"""Phase F sweep: clustered first pass (bench40m.ivf) + exact re-rank, nprobe sweep (PLAN, Phase F addendum).

    python -m bench40m.fsweep --k 65536 --train-run RUN --variant pca32-b4 --m 1 --exact-run RUN --sim-run RUN
                              [--nprobe 1 2 4 ...] [--bounded] [--level 40 --basis-level 40]
                              [--limit N | --tiles T ...] [--data-dir /mnt/data]

Recall@K after an exact re-rank of C candidates equals the share of the exact top-K among the C candidates, so it
is computed from the candidate list for every C = y*K; the re-rank itself is timed (cold) at C = 10*K. Run on an
otherwise idle machine (the load average is recorded).
"""

import argparse
import json
import os
import time
from pathlib import Path

import numpy as np

from bench40m import clusters, firstpass, ivf, layersel, rerank, runinfo
from bench40m.pca import basis_files, basis_for
from bench40m.simulate import VARIANTS
from bench40m.sweep import C_VALUES, KS, rss_mb
from earthgrep.config import Settings
from earthgrep_index.layerview import LayerView


def valid_index_cached(layer: LayerView, path: Path) -> dict:
    """firstpass.valid_index, kept on disk: it reads channel 0 of every cell (~5 min on the full layer)."""
    if path.exists():
        z = np.load(path)
        vi = {k: z[k] for k in z.files}
        vi["width"] = int(vi["width"])
        if vi["tile_start"][-1] != layer.n_valid:
            raise ValueError(f"{path} belongs to another layer")
        return vi
    vi = firstpass.valid_index(layer)
    np.savez(path, **vi)
    return vi


def valid_index_path(data_dir: Path, level: int, subset: str | None = None) -> Path:
    return Path(data_dir) / "work" / (f"valid-index-l{level}" + (f"-{subset}" if subset else "") + ".npz")


def check_assignment(work: Path, train_run: str, k: int, n_valid: int, level: int | None = None) -> None:
    """The cluster files in work/ must come from these centroids and this layer (they are keyed by level and k)."""
    meta = json.loads((work / "assign-meta.json").read_text())
    if meta["train_run"] != train_run or meta["k"] != k:
        raise ValueError(f"{work} was assigned with train run {meta['train_run']} (k={meta['k']}), not {train_run}")
    if level is not None and meta.get("level_m", level) != level:  # assignments made before 15 Oct have no level_m
        raise ValueError(f"{work} was assigned on l{meta['level_m']}, not l{level}")
    if meta["n_valid"] != n_valid:
        raise ValueError(f"{work}: n_valid {meta['n_valid']} != layer's {n_valid}")


def candidate_recall(ids: np.ndarray, exact_ids: np.ndarray) -> dict:
    """recall[K][C] = share of the exact top-K among the first C candidates."""
    out = {}
    for k in KS:
        top = set(exact_ids[:k].tolist())
        out[str(k)] = {str(c): len(top & set(ids[:c].tolist())) / k for c in C_VALUES if c % k == 0 and c <= len(ids)}
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--k", type=int, required=True)
    p.add_argument("--train-run", required=True)
    p.add_argument("--variant", required=True, choices=[v["name"] for v in VARIANTS])
    p.add_argument("--m", type=int, choices=(1, 2), required=True, help="clusters per cell: 1 (a) or 2 (b)")
    p.add_argument("--exact-run", required=True)
    p.add_argument("--sim-run", required=True)
    p.add_argument("--nprobe", type=int, nargs="+", default=[1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024])
    p.add_argument("--bounded", action="store_true", help="also run variant c (radius bound) at C = 1k and 10k")
    p.add_argument("--max-scan", type=float, default=0.3, help="stop the nprobe sweep past this share of cells")
    p.add_argument("--data-dir", type=Path, default=Settings().data_dir)
    p.add_argument("--year", type=int, default=2024)
    p.add_argument("--level", type=int, default=40)
    p.add_argument("--basis-level", type=int, default=40, help="the PCA basis of this level (results/)")
    p.add_argument("--threads", type=int, default=32)
    layersel.add_args(p)
    args = p.parse_args()
    var = next(v for v in VARIANTS if v["name"] == args.variant)
    layer = layersel.open_layer(args.data_dir / "layers" / str(args.year) / f"l{args.level}", args.limit, args.tiles)
    subset = layersel.subset_tag(args.limit, args.tiles)
    basis, _, bh = basis_for(*basis_files(args.basis_level, args.year))
    runinfo.check_run(args.data_dir, args.exact_run, args.level)
    runinfo.check_run(args.data_dir, args.sim_run, args.level, basis_hash=bh)  # its ranges are in this basis
    runinfo.check_run(args.data_dir, args.train_run, args.level)
    ex = dict(np.load(args.data_dir / "runs" / args.exact_run / "exact.npz"))
    if list(ex["tile_ids"]) != layer.tile_ids:
        raise ValueError("exact run was computed on other tiles than this layer")
    ranges = dict(np.load(args.data_dir / "runs" / args.sim_run / "ranges.npz"))
    params = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    run_id, run_dir = runinfo.start(params, args.data_dir, "fsweep")
    work = clusters.work_dir(args.data_dir, args.level, args.k, subset)
    check_assignment(work, args.train_run, args.k, layer.n_valid, args.level)
    cents = np.load(args.data_dir / "runs" / args.train_run / f"centroids-k{args.k}.npy")
    top2 = np.load(work / "top2.npy", mmap_mode="r")[:, : args.m]
    offsets = np.load(work / f"offsets-{args.m}.npy")
    vi = valid_index_cached(layer, valid_index_path(args.data_dir, args.level, subset))
    rss0 = rss_mb()
    index = ivf.build_ivf(layer, var, basis, ranges, cents, top2, offsets, work / f"order-{args.m}.npy")
    rss1 = rss_mb()
    load_before = os.getloadavg()
    c_max = max(C_VALUES)
    # warm-up: numba compile / cache load of the scanner, the bit select and the re-rank pool, outside every timing
    wr, _, _ = ivf.ivf_search(index, ex["q"][0], 1, 100)
    wt, wo = firstpass.rank_to_cell(vi, wr)
    rerank.rerank(layer, wt, wo, ex["q"][0], k=10, threads=args.threads, cold=False)
    sweep = []
    for nprobe in sorted(args.nprobe):
        rows = []
        for j, qid in enumerate(ex["query_ids"].tolist()):
            q = ex["q"][j]
            ranks, _, info = ivf.ivf_search(index, q, nprobe, c_max)
            t0 = time.perf_counter()
            tiles, offs = firstpass.rank_to_cell(vi, ranks)
            map_s = time.perf_counter() - t0
            ids = (tiles.astype(np.int64) << 32) | offs
            timed = {}
            for k in KS:
                c = 10 * k
                if c <= len(ids):
                    timed[str(c)] = {
                        mode: rerank.rerank(
                            layer, tiles[:c], offs[:c], q, k=k, threads=args.threads, cold=mode == "cold"
                        )[2]["total_s"]
                        for mode in ("cold", "warm")
                    }
            rows.append(
                {
                    "query_id": qid,
                    **info,
                    "map_s": round(map_s, 5),
                    "rerank_s": timed,
                    "recall": candidate_recall(ids, ex["ids"][j]),
                }
            )
        share = float(np.mean([r["cells_scanned"] for r in rows]) / layer.n_valid)
        sweep.append({"nprobe": nprobe, "scanned_share": round(share, 5), "queries": rows})
        print(json.dumps({"nprobe": nprobe, "scanned_share": round(share, 5)}))
        if share > args.max_scan:
            break
    bounded = []
    if args.bounded:
        for j, qid in enumerate(ex["query_ids"].tolist()):
            for c in (1_000, 10_000):
                t0 = time.perf_counter()
                _, _, info = ivf.ivf_search_bounded(index, ex["q"][j], c)
                bounded.append({"query_id": qid, "c": c, **info, "total_s": round(time.perf_counter() - t0, 4)})
    res = {
        "run_id": run_id,
        "k": args.k,
        "m": args.m,
        "variant": var,
        "basis_hash": bh,
        "n_valid": layer.n_valid,
        "code_bytes": int(index["codes"].nbytes),
        "order_bytes_on_ssd": int(index["order"].nbytes),
        "centroid_bytes": int(cents.nbytes),
        "build_s": index["build_s"],
        "bound_s": index["bound_s"],
        "rss_mb_before_build": round(rss0),
        "rss_mb_after_build": round(rss1),
        "load_avg_before": load_before,
        "load_avg_after": os.getloadavg(),
        "sweep": sweep,
        "bounded": bounded,
    }
    (run_dir / "fsweep.json").write_text(json.dumps(res))
    runinfo.finish(run_dir, {"build_s": index["build_s"]}, basis_hash=bh)
    print(json.dumps({"run_id": run_id, "build_s": index["build_s"], "code_gb": round(index["codes"].nbytes / 1e9, 1)}))


if __name__ == "__main__":
    main()
