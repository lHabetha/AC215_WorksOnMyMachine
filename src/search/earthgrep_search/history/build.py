"""Change-store build (phase 2 of docs/multiyear-change-store.md): the whole history of every cell that changes, its
rows aligned across years and ordered by clusters of 9-year trajectories.

    python -m earthgrep_search.history build s3://<data bucket> --out DIR --scratch DIR [--tau 0.90]

Steps (each step's result is kept on scratch, so a rerun after a crash skips finished work):
  select   per region, every year joined by cell id; the cells with min over older years of cos(v_Y, v_newest) < tau
           (share.py's rule) go to <scratch>/sel/<R>.ids (uint64, sorted) and <R>.traj (int8 [m, Y, 64], years
           ascending). The same histograms as share.py, for every region (the exact world numbers).
  train    a sample of kept trajectories, decoded and laid side by side (Y x 64 values) -> PCA to `dims` -> k-means with
           `coarse` centroids, then up to `fine` centroids inside each coarse cluster (cluster = coarse * fine + f).
  assign   per region: the cluster of every kept row; rows sorted by (cluster, id); the store files of the region;
           per cluster and year the sum of the members' decoded vectors.
  finish   per cluster and year the unit centroid and the radius (the largest distance of a member from it, so for
           a unit query q every member v has |q.v - q.c| <= radius: whole clusters can be skipped safely); manifest.

Store (<scratch>/store/, uploaded by infra/aws/history/vm.sh to s3://<data>/history/build/<run>/store/):
  manifest.json      build id, tau, years, k, coarse, fine, dims, regions {R: rows}, format, sources
  pca.f32            float32 [1 + dims, Y*64]: the mean row, then the components
  coarse.f32         float32 [coarse, dims]; fine.f32 float32 [coarse * fine, dims] (PCA space)
  centroids.f16      float16 [k, Y, 64]: unit centroid of each cluster per year (zeros for an empty cluster)
  radius.f32         float32 [k, Y]
  counts.u64         uint64 [k]: rows per cluster, all regions
  <R>.ids            uint64 [m]: the region's kept cells in cluster order
  <R>.clusters       uint64 [c, 3]: (cluster, first row, rows) of the region's non-empty clusters, ascending
  <R>.<year>         int8 [m, 64]: each row's vector in that year; row i is the same cell in every year's file
  <R>.mincos         float16 [m]: each row's min cos(v_Y, v_newest), so a smaller store (a lower tau) can be cut from
                     this one without a rebuild
Cells missing in one year (none in the 4 Nov 2026 world build, which has the same cells every year) get the newest
vector there and are counted in the manifest.
"""

import argparse
import json
import os
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from pathlib import Path
from typing import Any

import numpy as np

from earthgrep.aef import DIM, decode
from earthgrep.runlog import get_logger
from earthgrep_search.history.share import (
    NBINS,
    YEARS,
    bins,
    layer_keys,
    mem_bytes,
    read_region,
    served,
)
from earthgrep_search.remote import open_store

log = get_logger("history")
CHUNK = 1 << 18  # rows per decode chunk in assign/finish (Y x 64 float32 = 2.3 KiB a row)
# RAM bytes per cell while a region is joined (newest decoded + one year read); the 9 aligned years (576 B a cell) are
# a memory-mapped file on scratch, because the biggest regions (BR-AM, CA-NU) hold several hundred million cells.
SELECT_ROW_COST = 360
ASSIGN_ROW_COST = 64  # per kept row in assign (ids, cluster, order); the trajectories are memory-mapped


# --- select -----------------------------------------------------------------------------------------------------------


def select_region(store_url: str, keys: dict[int, str], region: str, tau: float, sel: Path, threads: int) -> dict:
    """Join one region's years, keep the cells that change, write sel/<R>.ids and .traj. Runs in a worker."""
    store = open_store(store_url)
    if store is None:
        raise SystemExit(f"cannot open {store_url}")
    t0 = time.time()
    years = sorted(keys)
    yn = len(years) - 1
    ids, vecs, nbytes = read_region(store, keys[years[yn]], region, threads)
    order = np.argsort(ids, kind="stable")
    ids = ids[order]
    n = len(ids)
    full = sel / f".{region}.full"
    traj = np.lib.format.open_memmap(full, mode="w+", dtype=np.int8, shape=(n, len(years), DIM))
    traj[:, yn] = vecs[order]
    del vecs, order
    key = np.empty((n, DIM), np.float16)
    for i in range(0, n, CHUNK):
        key[i : i + CHUNK] = decode(traj[i : i + CHUNK, yn])
    mincos = np.ones(n, np.float32)
    present = np.zeros((n, yn), bool)
    hist_year: dict[str, list[int]] = {}
    for yi, y in enumerate(years[:yn]):
        yids, yvecs, b = read_region(store, keys[y], region, threads)
        nbytes += b
        pos = np.searchsorted(ids, yids)
        hit = ids[np.minimum(pos, n - 1)] == yids if n else np.zeros(len(yids), bool)
        pos, yvecs = pos[hit], yvecs[hit]
        del yids, hit
        traj[pos, yi] = yvecs
        present[pos, yi] = True
        hist = np.zeros(NBINS, np.int64)
        for i in range(0, len(pos), CHUNK):
            p = pos[i : i + CHUNK]
            c = np.einsum("ij,ij->i", decode(yvecs[i : i + CHUNK]), key[p].astype(np.float32))
            hist += np.bincount(bins(c), minlength=NBINS)
            mincos[p] = np.minimum(mincos[p], c)
        hist_year[str(y)] = hist.tolist()
        del pos, yvecs
        missing = ~present[:, yi]
        if missing.any():
            traj[missing, yi] = traj[missing, yn]
    del key
    keep = np.flatnonzero(mincos < tau)
    tmp = sel / f".{region}.traj"
    with open(tmp, "wb") as f:
        for i in range(0, len(keep), CHUNK):
            f.write(traj[keep[i : i + CHUNK]].tobytes())
    ids[keep].astype("<u8").tofile(sel / f"{region}.ids")
    mincos[keep].astype("<f2").tofile(sel / f"{region}.mincos")
    tmp.rename(sel / f"{region}.traj")  # last: a .traj file means the region is finished
    del traj
    full.unlink()
    return {
        "region": region,
        "cells": n,
        "kept": len(keep),
        "hist_min": np.bincount(bins(mincos), minlength=NBINS).tolist(),
        "hist_year": hist_year,
        "missing_some_year": int((~present).any(axis=1).sum()),
        "bytes": nbytes,
        "seconds": round(time.time() - t0, 1),
    }


# --- train ------------------------------------------------------------------------------------------------------------


def nearest(x: np.ndarray, c: np.ndarray, chunk: int = 1 << 15) -> np.ndarray:
    """Index of the nearest row of c (squared Euclidean) for each row of x."""
    cn = np.einsum("ij,ij->i", c, c)
    out = np.empty(len(x), np.int64)
    for i in range(0, len(x), chunk):
        out[i : i + chunk] = np.argmin(cn[None, :] - 2 * x[i : i + chunk] @ c.T, axis=1)
    return out


def kmeans(x: np.ndarray, k: int, iters: int, rng: np.random.Generator) -> np.ndarray:
    """Lloyd's k-means from k distinct random rows; an empty cluster is reseeded with a random row."""
    k = min(k, len(x))
    c = x[rng.choice(len(x), size=k, replace=False)].astype(np.float32)
    for _ in range(iters):
        lab = nearest(x, c)
        sums = np.zeros_like(c, dtype=np.float64)
        np.add.at(sums, lab, x)
        cnt = np.bincount(lab, minlength=k)
        empty = cnt == 0
        c = (sums / np.maximum(cnt, 1)[:, None]).astype(np.float32)
        if empty.any():
            c[empty] = x[rng.choice(len(x), size=int(empty.sum()), replace=False)]
    return c


def flat(traj: np.ndarray) -> np.ndarray:
    """int8 [m, Y, 64] -> float32 [m, Y*64]: each year's unit vector side by side."""
    return decode(traj).reshape(len(traj), -1)


def train(sel: Path, kept: dict[str, int], sample: int, dims: int, coarse: int, fine: int, seed: int) -> dict:
    """PCA and the two-level k-means on a sample of kept trajectories (module docstring)."""
    rng = np.random.default_rng(seed)
    total = sum(kept.values())
    parts = []
    for r in sorted(kept):
        m = kept[r]
        s = min(m, round(sample * m / max(total, 1)))
        if s == 0:
            continue
        traj = np.memmap(sel / f"{r}.traj", np.int8, "r").reshape(m, len(YEARS), DIM)
        parts.append(flat(traj[np.sort(rng.choice(m, size=s, replace=False))]))
    x = np.concatenate(parts)
    del parts
    mean = x.mean(axis=0)
    x -= mean
    w, v = np.linalg.eigh((x.T @ x) / len(x))
    comps = v[:, ::-1][:, :dims].T.astype(np.float32)  # [dims, Y*64], largest variance first
    explained = float(w[::-1][:dims].sum() / w.sum())
    p = x @ comps.T
    del x
    cc = kmeans(p, coarse, 20, rng)
    lab = nearest(p, cc)
    fc = np.repeat(cc, fine, axis=0)  # unused fine slots copy the coarse centroid: nearest() never picks them
    for c in range(len(cc)):
        members = p[lab == c]
        kf = min(fine, len(members) // 4)
        if kf >= 2:
            fc[c * fine : c * fine + kf] = kmeans(members, kf, 15, rng)
    return {"mean": mean.astype(np.float32), "comps": comps, "coarse": cc, "fine": fc, "explained": explained}


def assign(model: dict, x: np.ndarray, fine: int) -> np.ndarray:
    """Cluster ids (coarse * fine + f) of flat trajectories x [m, Y*64]."""
    p = (x - model["mean"]) @ model["comps"].T
    lc = nearest(p, model["coarse"])
    out = np.empty(len(x), np.int64)
    order = np.argsort(lc, kind="stable")
    cs, starts = np.unique(lc[order], return_index=True)
    for c, idx in zip(cs, np.split(order, starts[1:]), strict=True):
        out[idx] = c * fine + nearest(p[idx], model["fine"][c * fine : (c + 1) * fine])
    return out


# --- assign + write ---------------------------------------------------------------------------------------------------


def assign_region(sel: Path, out: Path, region: str, m: int, model_file: Path, fine: int) -> dict:
    """Store files of one region; returns its clusters and per-cluster, per-year vector sums. Runs in a worker."""
    t0 = time.time()
    model = dict(np.load(model_file))
    years = len(YEARS)
    ids = np.fromfile(sel / f"{region}.ids", dtype="<u8")
    traj = np.memmap(sel / f"{region}.traj", np.int8, "r").reshape(m, years, DIM)
    cl = np.empty(m, np.int64)
    for i in range(0, m, CHUNK):
        cl[i : i + CHUNK] = assign(model, flat(np.asarray(traj[i : i + CHUNK])), fine)
    order = np.lexsort((ids, cl))
    cl = cl[order]
    ids[order].astype("<u8").tofile(out / f"{region}.ids")
    np.fromfile(sel / f"{region}.mincos", dtype="<f2")[order].tofile(out / f"{region}.mincos")
    uniq, first, counts = np.unique(cl, return_index=True, return_counts=True)
    local = np.repeat(np.arange(len(uniq)), counts)
    sums = np.zeros((len(uniq), years, DIM), np.float64)
    for y, year in enumerate(YEARS):
        with open(out / f".{region}.{year}", "wb") as f:
            for i in range(0, m, CHUNK):
                rows = np.asarray(traj[order[i : i + CHUNK], y])
                f.write(rows.tobytes())
                np.add.at(sums[:, y], local[i : i + CHUNK], decode(rows))
    for year in YEARS:
        (out / f".{region}.{year}").rename(out / f"{region}.{year}")
    clusters = np.stack([uniq, first, counts], axis=1).astype("<u8")
    clusters.tofile(out / f".{region}.clusters")
    (out / f".{region}.clusters").rename(out / f"{region}.clusters")  # last: marks the region done
    return {"region": region, "clusters": uniq, "counts": counts, "sums": sums, "seconds": round(time.time() - t0, 1)}


def radius_region(out: Path, region: str, m: int, k: int) -> tuple[np.ndarray, np.ndarray]:
    """(clusters, min cos [c, Y] of a member to its cluster's centroid) of one region. Runs in a worker."""
    centroids = np.memmap(out / "centroids.f16", "<f2", "r").reshape(k, len(YEARS), DIM)
    clusters = np.fromfile(out / f"{region}.clusters", dtype="<u8").reshape(-1, 3).astype(np.int64)
    cl = np.repeat(clusters[:, 0], clusters[:, 2])
    local = np.repeat(np.arange(len(clusters)), clusters[:, 2])
    mins = np.ones((len(clusters), len(YEARS)), np.float32)
    for y, year in enumerate(YEARS):
        v = np.memmap(out / f"{region}.{year}", np.int8, "r").reshape(m, DIM)
        for i in range(0, m, CHUNK):
            cen = centroids[cl[i : i + CHUNK], y].astype(np.float32)
            c = np.einsum("ij,ij->i", decode(np.asarray(v[i : i + CHUNK])), cen)
            np.minimum.at(mins[:, y], local[i : i + CHUNK], c.astype(np.float32))
    return clusters[:, 0], mins


# --- driver -----------------------------------------------------------------------------------------------------------


def run_pool(
    tasks: list[tuple[str, int]],
    submit: Callable[[ProcessPoolExecutor, str], Future],
    workers: int,
    budget: int,
    done: Callable[[str, Any], None],
) -> None:
    """Run submit(pool, name) for (name, ram need) tasks, biggest first, within `budget` bytes of RAM; then
    done(name, result) for each finished one (in the parent)."""
    queue = sorted(tasks, key=lambda t: -t[1])
    # One BLAS thread per worker (many workers already use every core). The parent loaded its BLAS before, so its own
    # matrix products (train) keep all threads; the workers start from a fresh interpreter and read these.
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[var] = "1"
    with ProcessPoolExecutor(workers) as pool:
        running: dict[Future, tuple[str, int]] = {}
        while queue or running:
            reserved = sum(n for _, n in running.values())
            while queue and len(running) < workers:
                fit = next((t for t in queue if not running or reserved + t[1] <= budget), None)
                if fit is None:
                    break
                queue.remove(fit)
                running[submit(pool, fit[0])] = fit
                reserved += fit[1]
            finished, _ = wait(running, return_when=FIRST_COMPLETED)
            for f in finished:
                name, _ = running.pop(f)
                done(name, f.result())


def run_build(args: argparse.Namespace) -> dict:
    store = open_store(args.store)
    if store is None:
        raise SystemExit(f"cannot open {args.store}")
    years = tuple(YEARS)
    keys, cells = layer_keys(store, years, args.level)
    regions = [r for r in (args.regions or sorted(cells)) if served(r) and cells[r] > 0]
    scratch, out = Path(args.scratch), Path(args.out)
    sel, st = scratch / "sel", scratch / "store"
    for d in (sel, st, out / "regions"):
        d.mkdir(parents=True, exist_ok=True)
    budget = int(mem_bytes() * args.mem_frac)
    t0 = time.time()
    k = args.coarse * args.fine
    log.info("build start", extra={"regions": len(regions), "cells": sum(cells[r] for r in regions), "tau": args.tau})

    # select
    stats: dict[str, dict] = {}
    for r in regions:
        f = out / "regions" / f"{r}.json"
        if f.is_file() and (sel / f"{r}.traj").is_file():
            stats[r] = json.loads(f.read_text())
    todo = [(r, cells[r] * SELECT_ROW_COST + (1 << 30)) for r in regions if r not in stats]
    total = sum(cells[r] for r, _ in todo)
    done_cells = [0]

    def selected(r: str, res: dict) -> None:
        (out / "regions" / f"{r}.json").write_text(json.dumps(res))
        stats[r] = res
        done_cells[0] += cells[r]
        log.info(
            "select done",
            extra={
                "region": r,
                "kept": round(res["kept"] / max(res["cells"], 1), 4),
                "seconds": res["seconds"],
                "progress": f"{done_cells[0] / max(total, 1):.1%}",
                "minutes": round((time.time() - t0) / 60, 1),
            },
        )

    run_pool(
        todo,
        lambda pool, r: pool.submit(select_region, args.store, keys, r, args.tau, sel, args.threads),
        args.workers,
        budget,
        selected,
    )
    kept = {r: stats[r]["kept"] for r in regions}
    log.info("select finished", extra={"kept": sum(kept.values()), "cells": sum(s["cells"] for s in stats.values())})

    # train
    model_file = scratch / "model.npz"
    if model_file.is_file():
        model = dict(np.load(model_file))
    else:
        model = train(sel, kept, args.sample, args.dims, args.coarse, args.fine, args.seed)
        np.savez(scratch / "model.tmp.npz", **model)
        (scratch / "model.tmp.npz").rename(model_file)
    log.info("train done", extra={"explained": float(model["explained"]), "minutes": round((time.time() - t0) / 60, 1)})

    # assign
    sums = np.zeros((k, len(years), DIM), np.float64)
    counts = np.zeros(k, np.int64)
    partial = scratch / "sums.npz"
    finished: set[str] = set()
    if partial.is_file():
        z = np.load(partial)
        sums, counts, finished = z["sums"], z["counts"], set(z["regions"].tolist())

    def assigned(r: str, res: dict) -> None:
        sums[res["clusters"]] += res["sums"]
        counts[res["clusters"]] += res["counts"]
        finished.add(r)
        log.info("assign done", extra={"region": r, "seconds": res["seconds"], "left": len(regions) - len(finished)})

    todo = [(r, kept[r] * ASSIGN_ROW_COST + (2 << 30)) for r in regions if kept[r] and r not in finished]
    run_pool(
        todo,
        lambda pool, r: pool.submit(assign_region, sel, st, r, kept[r], model_file, args.fine),
        args.workers,
        budget,
        assigned,
    )
    np.savez(scratch / "sums.tmp.npz", sums=sums, counts=counts, regions=np.array(sorted(finished)))
    (scratch / "sums.tmp.npz").rename(partial)

    # finish
    norm = np.linalg.norm(sums, axis=2, keepdims=True)
    centroids = (sums / np.where(norm > 0, norm, 1)).astype(np.float16)
    centroids.astype("<f2").tofile(st / "centroids.f16")  # the radius workers memory-map it
    mins = np.ones((k, len(years)), np.float32)

    def radii(r: str, res: tuple[np.ndarray, np.ndarray]) -> None:
        mins[res[0]] = np.minimum(mins[res[0]], res[1])

    run_pool(
        [(r, kept[r] * 40 + (1 << 30)) for r in regions if kept[r]],
        lambda pool, r: pool.submit(radius_region, st, r, kept[r], k),
        args.workers,
        budget,
        radii,
    )
    # + 1e-3: float32 sums of float16 centroids; the bound must hold for every member
    radius = (np.sqrt(np.maximum(0.0, 2 - 2 * mins)) + 1e-3).astype(np.float32)
    np.concatenate([model["mean"][None], model["comps"]]).astype("<f4").tofile(st / "pca.f32")
    model["coarse"].astype("<f4").tofile(st / "coarse.f32")
    model["fine"].astype("<f4").tofile(st / "fine.f32")
    radius.astype("<f4").tofile(st / "radius.f32")
    counts.astype("<u8").tofile(st / "counts.u64")
    build_id = f"history-tau{args.tau:.2f}-k{k}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
    manifest = {
        "build_id": build_id,
        "format_version": 1,
        "tau": args.tau,
        "rule": "a cell is stored when min over older years of cos(v_Y, v_newest) < tau",
        "years": list(years),
        "k": k,
        "coarse": args.coarse,
        "fine": args.fine,
        "dims": args.dims,
        "pca_explained": float(model["explained"]),
        "sources": keys,
        "cells_total": sum(s["cells"] for s in stats.values()),
        "rows_total": int(sum(kept.values())),
        "missing_some_year": int(sum(s["missing_some_year"] for s in stats.values())),
        "regions": {r: {"cells": stats[r]["cells"], "rows": kept[r]} for r in regions},
        "format": dict(_FORMAT),
        "attribution": "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google "
        "DeepMind. (CC-BY 4.0)",
    }
    (st / "manifest.json").write_text(json.dumps(manifest, indent=1))
    summary = {k2: manifest[k2] for k2 in ("build_id", "tau", "k", "cells_total", "rows_total", "pca_explained")}
    summary["store_bytes"] = sum(p.stat().st_size for p in st.iterdir() if p.is_file())
    summary["minutes"] = round((time.time() - t0) / 60, 1)
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    log.info("build done", extra=summary)
    return summary


_FORMAT = {
    "pca.f32": "float32 [1 + dims, Y*64]: mean row, then the components",
    "coarse.f32": "float32 [coarse, dims]",
    "fine.f32": "float32 [coarse * fine, dims]; cluster id = coarse * fine + f",
    "centroids.f16": "float16 [k, Y, 64]: unit centroid per cluster and year",
    "radius.f32": "float32 [k, Y]: max ||v - c|| of a member",
    "counts.u64": "uint64 [k]",
    "<R>.ids": "uint64 [m] in cluster order",
    "<R>.clusters": "uint64 [c, 3]: (cluster, first row, rows)",
    "<R>.<year>": "int8 [m, 64]; row i is the same cell in every year",
    "<R>.mincos": "float16 [m]: min over older years of cos(v_Y, v_newest), always < tau",
    "vectors": "AEF int8 quantisation unchanged; de-quantise with (v/127.5)**2 * sign(v)",
}


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("build", help="build the change store (module docstring)")
    p.add_argument("store", help="s3://<data bucket> or a local directory holding index/")
    p.add_argument("--out", required=True, help="logs, per-region stats and the summary")
    p.add_argument("--scratch", required=True, help="local disk for the selected rows and the store (TBs)")
    p.add_argument("--tau", type=float, default=0.90)
    p.add_argument("--regions", nargs="+", help="only these regions (tests, trial runs)")
    p.add_argument("--level", type=int, default=40)
    p.add_argument("--coarse", type=int, default=1024)
    p.add_argument("--fine", type=int, default=256)
    p.add_argument("--dims", type=int, default=96)
    p.add_argument("--sample", type=int, default=8_000_000, help="trajectories to train PCA and k-means on")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    p.add_argument("--threads", type=int, default=16)
    p.add_argument("--mem-frac", type=float, default=0.75)
    p.set_defaults(func=run_build)
