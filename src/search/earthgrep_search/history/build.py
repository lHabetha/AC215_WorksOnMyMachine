"""Change-store build (phase 2 of docs/multiyear-change-store.md): the whole history of every cell that changes, its
rows aligned across years and ordered by clusters of 9-year trajectories.

    python -m earthgrep_search.history build s3://<data bucket> --out DIR --scratch DIR [--tau 0.90]

Steps (each step's result is kept on scratch, so a rerun after a crash skips finished work):
  select   per region, every year joined by cell id in RAM; the cells with min over older years of
           cos(v_Y, v_newest) < tau (share.py's rule) go to <scratch>/sel/<R>.ids (uint64, sorted), <R>.mincos and one
           file per year <R>.<year> (int8 [m, 64], row i = the same cell in every year); <R>.json (written last)
           marks the region finished and holds the same histograms as share.py (the exact world numbers).
           <R>.sample (int8 [s, Y, 64]) is a seeded random part of the kept rows, the training sample.
           infra/aws/history/vm.sh copies sel/ to S3 as regions finish and back at the start of a rerun.
  train    the set-aside sample of kept trajectories (at most `sample`), decoded and laid side by side (Y x 64
           values) -> PCA to `dims` -> k-means with `coarse` centroids, then up to `fine` centroids inside each
           coarse cluster (cluster = coarse * fine + f).
  assign   per region: the cluster of every kept row; rows sorted by (cluster, id); the store files of the region;
           per cluster and year the sum of the members' decoded vectors.
  finish   per cluster and year the unit centroid and the radius (the largest distance of a member from it, so for
           a unit query q every member v has |q.v - q.c| <= radius: whole clusters can be skipped safely); manifest.

Speed (5 Nov 2026): the first world build (an older select that scattered each year into a memory-mapped [n, Y, 64]
file, one core per region) managed 21 % of the cells in 10 h and was stopped. Now every step splits a region into
chunks over `--threads` threads (numpy releases the GIL), so the biggest regions (BR-AM, CA-NU: several hundred
million cells) use many cores; a year is scattered in RAM and written to scratch sequentially.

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
import zlib
from collections.abc import Callable, Iterable
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any

import numpy as np

from earthgrep.aef import DIM, MASKED
from earthgrep.runlog import get_logger
from earthgrep_search.history.share import (
    NBINS,
    YEARS,
    bins,
    layer_keys,
    mem_bytes,
    read_region,
    region_keys,
    served,
)
from earthgrep_search.remote import open_store

log = get_logger("history")
CHUNK = 1 << 18  # rows per chunk handed to a thread (Y x 64 float32 = 2.3 KiB a row in train/assign)
SEL_FORMAT = 2  # sel/ layout version: a rerun redoes regions written by another layout
# RAM bytes per cell while a region is joined: ids 8 + newest 64 + mincos 4 + seen 1 + one year scattered 64 + the year
# being read (file buffer 72 + ids 8 + vectors 64 while it is unpacked), rounded up.
SELECT_ROW_COST = 300
# per kept row in assign: ids, clusters, order, lexsort scratch (40) + one year's column and its reordered copy (128)
ASSIGN_ROW_COST = 200
SAMPLE_OVER = 1.5  # select sets aside this many times the training sample; train draws from them


ROW = np.dtype((np.void, DIM))  # one int8 vector as a single item: fancy indexing copies rows 20x faster than [n, 64]


def spans(n: int, size: int = CHUNK) -> list[tuple[int, int]]:
    return [(a, min(a + size, n)) for a in range(0, n, size)]


def rows_of(a: np.ndarray) -> np.ndarray:
    """int8 [n, 64] (C-contiguous, or a memory map) as [n] items of ROW."""
    return a.view(ROW).reshape(len(a))


def decode(vectors: np.ndarray) -> np.ndarray:
    """earthgrep.aef.decode, 3x faster: (v/127.5)**2 * sign(v) is v * |v| up to a constant that the normalisation
    removes. Same results to float32 rounding (tests/test_history_build.py); masked rows (-128) are zeros."""
    f = np.asarray(vectors, dtype=np.int8).astype(np.float32)
    f *= np.abs(f)
    n = np.sqrt(np.einsum("...i,...i->...", f, f))
    n[(vectors[..., 0] == MASKED) | (n == 0)] = np.inf
    f /= n[..., None]
    return f


# --- select -----------------------------------------------------------------------------------------------------------


def _join_year(
    ids: np.ndarray,
    newest: np.ndarray,
    yids: np.ndarray,
    yvecs: np.ndarray,
    col: np.ndarray,
    mincos: np.ndarray,
    seen: np.ndarray,
    span: tuple[int, int],
) -> np.ndarray:
    """One chunk of an older year: scatter its vectors into col (rows of ids), lower mincos; returns the histogram of
    cos(v_Y, v_newest). Chunks of one year touch disjoint rows (ids are unique), so threads need no lock."""
    a, z = span
    q = yids[a:z]
    pos = np.minimum(np.searchsorted(ids, q), len(ids) - 1)
    hit = ids[pos] == q
    pos, v = pos[hit], yvecs[a:z][hit]
    rows_of(col)[pos] = rows_of(v)
    seen[pos] += 1
    c = np.einsum("ij,ij->i", decode(v), decode(np.take(newest, pos, axis=0)))
    mincos[pos] = np.minimum(mincos[pos], c)
    return np.bincount(bins(c), minlength=NBINS)


def _gather(src: np.ndarray, keep: np.ndarray, dst: Path, pool: ThreadPoolExecutor) -> None:
    """src[keep] (rows ascending) to dst, written under a dot name and renamed when complete."""
    tmp = dst.with_name(f".{dst.name}")
    with open(tmp, "wb") as f:
        for part in pool.map(lambda s: np.take(src, keep[s[0] : s[1]], axis=0), spans(len(keep), 1 << 20)):
            f.write(part.tobytes())
    tmp.rename(dst)


def select_region(
    store_url: str,
    keys: dict[int, str],
    region: str,
    tau: float,
    sel: Path,
    threads: int,
    io_threads: int,
    chunk: int = CHUNK,
    sample_rate: float = 0.0,
) -> dict:
    """Join one region's years, keep the cells that change, write sel/<R>.* (module docstring). Runs in a worker."""
    store = open_store(store_url)
    if store is None:
        raise SystemExit(f"cannot open {store_url}")
    t0 = time.time()
    years = sorted(keys)
    yn = len(years) - 1
    for p in sel.glob(f".{region}.*"):
        p.unlink()
    ids, vecs, nbytes = read_region(store, keys[years[yn]], region, io_threads)
    order = np.argsort(ids, kind="stable")
    ids = ids[order]
    newest = vecs[order]
    del vecs, order
    n = len(ids)
    if n > 1 and (ids[1:] == ids[:-1]).any():
        raise ValueError(f"{region}: duplicate cell ids in {years[yn]}")
    mincos = np.ones(n, np.float32)
    seen = np.zeros(n, np.uint8)
    hist_year: dict[str, list[int]] = {}
    full = {y: sel / f".{region}.full.{y}" for y in years[:yn]}
    timing = {"read": 0.0, "join": 0.0, "write": 0.0}
    with ThreadPoolExecutor(threads) as pool:
        if n:
            col = np.empty((n, DIM), np.int8)
            for y in years[:yn]:
                t = time.time()
                yids, yvecs, b = read_region(store, keys[y], region, io_threads)
                nbytes += b
                timing["read"] += time.time() - t
                t = time.time()
                col[:] = newest  # a cell missing this year keeps its newest vector (module docstring)
                hist = np.zeros(NBINS, np.int64)
                for h in pool.map(
                    lambda s: _join_year(ids, newest, yids, yvecs, col, mincos, seen, s),  # noqa: B023 (consumed here)
                    spans(len(yids), chunk),
                ):
                    hist += h
                hist_year[str(y)] = hist.tolist()
                del yids, yvecs
                timing["join"] += time.time() - t
                t = time.time()
                col.tofile(full[y])
                timing["write"] += time.time() - t
            del col
        t = time.time()
        keep = np.flatnonzero(mincos < tau)
        # the training sample, taken now while the year files are in the page cache (train reading scattered rows of
        # 5 TB later would take hours); seeded by the region name, so a rerun draws the same rows
        rng = np.random.default_rng(zlib.crc32(region.encode()))
        picked = keep[rng.random(len(keep)) < sample_rate]
        sample = np.empty((len(picked), len(years), DIM), np.int8)
        for yi, y in enumerate(years[:yn]):
            src = np.memmap(full[y], np.int8, "r", shape=(n, DIM)) if n else np.zeros((0, DIM), np.int8)
            _gather(src, keep, sel / f"{region}.{y}", pool)
            sample[:, yi] = np.take(src, picked, axis=0)
            del src
            full[y].unlink(missing_ok=True)
        _gather(newest, keep, sel / f"{region}.{years[yn]}", pool)
        sample[:, yn] = np.take(newest, picked, axis=0)
        sample.tofile(sel / f".{region}.sample")
        (sel / f".{region}.sample").rename(sel / f"{region}.sample")
        timing["write"] += time.time() - t
    ids[keep].astype("<u8").tofile(sel / f"{region}.ids")
    mincos[keep].astype("<f2").tofile(sel / f"{region}.mincos")
    res = {
        "format": SEL_FORMAT,
        "region": region,
        "tau": tau,
        "years": years,
        "cells": n,
        "kept": len(keep),
        "sample": len(picked),
        "sample_rate": sample_rate,
        "hist_min": np.bincount(bins(mincos), minlength=NBINS).tolist(),
        "hist_year": hist_year,
        "missing_some_year": int((seen < yn).sum()),
        "bytes": nbytes,
        "seconds": round(time.time() - t0, 1),
        "timing": {k: round(v, 1) for k, v in timing.items()},
    }
    tmp = sel / f".{region}.json"
    tmp.write_text(json.dumps(res))
    tmp.rename(sel / f"{region}.json")  # last: the region is finished
    return res


def selected_ok(sel: Path, region: str, tau: float, years: Iterable[int]) -> dict | None:
    """The select result of a region if sel/ holds a complete one for this tau and layout (e.g. copied back from S3
    after a stopped run), else None."""
    f = sel / f"{region}.json"
    if not f.is_file():
        return None
    try:
        res = json.loads(f.read_text())
    except ValueError:
        return None
    if res.get("format") != SEL_FORMAT or res.get("tau") != tau or res.get("years") != list(years):
        return None
    m = res["kept"]
    want = {f"{region}.ids": 8 * m, f"{region}.mincos": 2 * m} | {f"{region}.{y}": DIM * m for y in res["years"]}
    want[f"{region}.sample"] = res["sample"] * len(res["years"]) * DIM
    for name, size in want.items():
        p = sel / name
        if not p.is_file() or p.stat().st_size != size:
            return None
    return res


def columns(sel: Path, region: str, m: int) -> dict[int, np.ndarray]:
    """The region's selected rows, one read-only int8 [m, 64] memory map per year."""
    return {y: np.memmap(sel / f"{region}.{y}", np.int8, "r", shape=(m, DIM)) for y in YEARS} if m else {}


def trajectories(cols: dict[int, np.ndarray], rows: np.ndarray | slice) -> np.ndarray:
    """int8 [len, Y, 64] of the given rows, years ascending."""
    if isinstance(rows, slice):
        return np.stack([np.asarray(cols[y][rows]) for y in YEARS], axis=1)
    return np.stack([np.take(cols[y], rows, axis=0) for y in YEARS], axis=1)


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
        cnt = np.bincount(lab, minlength=k)
        sums = np.stack([np.bincount(lab, weights=x[:, j], minlength=k) for j in range(x.shape[1])], axis=1)
        empty = cnt == 0
        c = (sums / np.maximum(cnt, 1)[:, None]).astype(np.float32)
        if empty.any():
            c[empty] = x[rng.choice(len(x), size=int(empty.sum()), replace=False)]
    return c


def flat(traj: np.ndarray) -> np.ndarray:
    """int8 [m, Y, 64] -> float32 [m, Y*64]: each year's unit vector side by side."""
    return decode(traj).reshape(len(traj), -1)


def train(sel: Path, regions: list[str], sample: int, dims: int, coarse: int, fine: int, seed: int) -> dict:
    """PCA and the two-level k-means on the trajectories that select set aside (<R>.sample), at most `sample` of
    them (module docstring)."""
    rng = np.random.default_rng(seed)
    parts = [np.fromfile(sel / f"{r}.sample", np.int8).reshape(-1, len(YEARS), DIM) for r in sorted(regions)]
    traj = np.concatenate(parts)
    del parts
    if len(traj) > sample:
        traj = traj[np.sort(rng.choice(len(traj), size=sample, replace=False))]
    x = flat(traj)
    del traj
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
    order = np.argsort(lab, kind="stable")
    cs, starts = np.unique(lab[order], return_index=True)
    for c, idx in zip(cs, np.split(order, starts[1:]), strict=True):
        kf = min(fine, len(idx) // 4)
        if kf >= 2:
            fc[c * fine : c * fine + kf] = kmeans(p[idx], kf, 15, rng)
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


def _segments(local: np.ndarray, a: int, z: int) -> tuple[np.ndarray, np.ndarray]:
    """(clusters, first offsets within [a, z)) of a sorted run of local cluster numbers."""
    u, s = np.unique(local[a:z], return_index=True)
    return u, s


def _label(model: dict, cols: dict[int, np.ndarray], fine: int, cl: np.ndarray, s: tuple[int, int]) -> None:
    cl[s[0] : s[1]] = assign(model, flat(trajectories(cols, slice(*s))), fine)


def _sums(local: np.ndarray, rows: np.ndarray, s: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    u, first = _segments(local, *s)
    return u, np.add.reduceat(decode(rows[s[0] : s[1]]), first, axis=0)


def _lows(
    local: np.ndarray, cen: np.ndarray, cl: np.ndarray, v: np.ndarray, s: tuple[int, int]
) -> tuple[np.ndarray, np.ndarray]:
    a, z = s
    c = np.einsum("ij,ij->i", decode(np.asarray(v[a:z])), cen[cl[a:z]].astype(np.float32))
    u, first = _segments(local, a, z)
    return u, np.minimum.reduceat(c, first)


def assign_region(
    sel: Path, out: Path, region: str, m: int, model_file: Path, fine: int, threads: int, chunk: int = CHUNK
) -> dict:
    """Store files of one region; returns its clusters and per-cluster, per-year vector sums. Runs in a worker."""
    t0 = time.time()
    model = dict(np.load(model_file))
    years = len(YEARS)
    ids = np.fromfile(sel / f"{region}.ids", dtype="<u8")
    cols = columns(sel, region, m)
    labels = np.empty(m, np.int64)
    with ThreadPoolExecutor(threads) as pool:
        list(pool.map(lambda s: _label(model, cols, fine, labels, s), spans(m, chunk)))
        order = np.lexsort((ids, labels))
        ids[order].astype("<u8").tofile(out / f"{region}.ids")
        np.fromfile(sel / f"{region}.mincos", dtype="<f2")[order].tofile(out / f"{region}.mincos")
        uniq, first, counts = np.unique(labels[order], return_index=True, return_counts=True)
        ids = labels = np.empty(0)  # free them
        local = np.repeat(np.arange(len(uniq)), counts)
        # float32 sums: a centroid only needs the direction; the radius below is measured against the stored centroid
        sums = np.zeros((len(uniq), years, DIM), np.float32)
        for y, year in enumerate(YEARS):
            rows = np.take(np.fromfile(sel / f"{region}.{year}", np.int8).reshape(m, DIM), order, axis=0)
            rows.tofile(out / f".{region}.{year}")
            for u, part in pool.map(lambda s, r=rows: _sums(local, r, s), spans(m, chunk)):
                sums[u, y] += part  # a cluster cut by a chunk edge gets two parts: added one after the other
    for year in YEARS:
        (out / f".{region}.{year}").rename(out / f"{region}.{year}")
    clusters = np.stack([uniq, first, counts], axis=1).astype("<u8")
    clusters.tofile(out / f".{region}.clusters")
    (out / f".{region}.clusters").rename(out / f"{region}.clusters")  # last: marks the region done
    return {"region": region, "clusters": uniq, "counts": counts, "sums": sums, "seconds": round(time.time() - t0, 1)}


def radius_region(
    out: Path, region: str, m: int, k: int, threads: int, chunk: int = CHUNK
) -> tuple[np.ndarray, np.ndarray]:
    """(clusters, min cos [c, Y] of a member to its cluster's centroid) of one region. Runs in a worker."""
    centroids = np.memmap(out / "centroids.f16", "<f2", "r").reshape(k, len(YEARS), DIM)
    clusters = np.fromfile(out / f"{region}.clusters", dtype="<u8").reshape(-1, 3).astype(np.int64)
    cl = np.repeat(clusters[:, 0], clusters[:, 2])
    local = np.repeat(np.arange(len(clusters)), clusters[:, 2])
    mins = np.ones((len(clusters), len(YEARS)), np.float32)
    with ThreadPoolExecutor(threads) as pool:
        for y, year in enumerate(YEARS):
            v = np.memmap(out / f"{region}.{year}", np.int8, "r").reshape(m, DIM)
            cen = np.ascontiguousarray(centroids[:, y])  # [k, 64] float16, 8 MiB
            for u, part in pool.map(lambda s, c=cen, vy=v: _lows(local, c, cl, vy, s), spans(m, chunk)):
                mins[u, y] = np.minimum(mins[u, y], part)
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
    # One BLAS thread per call: the workers split regions over their own threads. The parent loaded its BLAS before,
    # so its own matrix products (train) keep all threads; the workers start from a fresh interpreter and read these.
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
    if args.layer_roots:
        rkeys, cells = region_keys(store, years, args.level, args.layer_roots)
        keys: dict = {"roots": args.layer_roots, "builds": sorted({k for v in rkeys.values() for k in v.values()})}
    else:
        one, cells = layer_keys(store, years, args.level)
        rkeys, keys = {r: one for r in cells}, one
    regions = [r for r in (args.regions or sorted(cells)) if served(r) and cells[r] > 0]
    scratch, out = Path(args.scratch), Path(args.out)
    sel, st = scratch / "sel", scratch / "store"
    for d in (sel, st, out / "regions"):
        d.mkdir(parents=True, exist_ok=True)
    budget = int(mem_bytes() * args.mem_frac)
    t0 = time.time()
    k = args.coarse * args.fine
    log.info(
        "build start",
        extra={
            "regions": len(regions),
            "cells": sum(cells[r] for r in regions),
            "tau": args.tau,
            "workers": args.workers,
            "threads": args.threads,
            "budget_gb": round(budget / 1e9),
        },
    )

    # select
    stats: dict[str, dict] = {}
    for r in regions:
        res = selected_ok(sel, r, args.tau, years)
        if res is not None:
            stats[r] = res
    todo = [(r, cells[r] * SELECT_ROW_COST + (1 << 30)) for r in regions if r not in stats]
    total = sum(cells[r] for r in regions)
    # set aside SAMPLE_OVER x `sample` trajectories if a quarter of all cells change (the storage test: about a third)
    rate = min(1.0, SAMPLE_OVER * args.sample / max(1, total) / 0.25)
    done_cells = [sum(cells[r] for r in stats)]
    log.info("select resume", extra={"regions_done": len(stats), "regions_left": len(todo)})

    def selected(r: str, res: dict) -> None:
        (out / "regions" / f"{r}.json").write_text(json.dumps(res))
        stats[r] = res
        done_cells[0] += cells[r]
        log.info(
            "select done",
            extra={
                "region": r,
                "cells": res["cells"],
                "kept": round(res["kept"] / max(res["cells"], 1), 4),
                "seconds": res["seconds"],
                "timing": res["timing"],
                "progress": f"{done_cells[0] / max(total, 1):.1%}",
                "minutes": round((time.time() - t0) / 60, 1),
            },
        )

    run_pool(
        todo,
        lambda pool, r: pool.submit(
            select_region, args.store, rkeys[r], r, args.tau, sel, args.threads, args.io_threads, args.chunk, rate
        ),
        args.workers,
        budget,
        selected,
    )
    kept = {r: stats[r]["kept"] for r in regions}
    log.info(
        "select finished",
        extra={
            "kept": sum(kept.values()),
            "cells": sum(s["cells"] for s in stats.values()),
            "minutes": round((time.time() - t0) / 60, 1),
        },
    )
    if args.select_only:
        return {"regions": len(regions), "kept": sum(kept.values()), "minutes": round((time.time() - t0) / 60, 1)}

    # train
    model_file = scratch / "model.npz"
    if model_file.is_file():
        model = dict(np.load(model_file))
    else:
        model = train(sel, [r for r in regions if kept[r]], args.sample, args.dims, args.coarse, args.fine, args.seed)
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
        log.info(
            "assign done",
            extra={
                "region": r,
                "seconds": res["seconds"],
                "left": len(regions) - len(finished),
                "minutes": round((time.time() - t0) / 60, 1),
            },
        )

    todo = [(r, kept[r] * ASSIGN_ROW_COST + (2 << 30)) for r in regions if kept[r] and r not in finished]
    run_pool(
        todo,
        lambda pool, r: pool.submit(
            assign_region, sel, st, r, kept[r], model_file, args.fine, args.threads, args.chunk
        ),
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
        lambda pool, r: pool.submit(radius_region, st, r, kept[r], k, args.threads, args.chunk),
        args.workers,
        budget,
        radii,
    )
    log.info("radius done", extra={"minutes": round((time.time() - t0) / 60, 1)})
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
    cpus = os.cpu_count() or 1
    p = sub.add_parser("build", help="build the change store (module docstring)")
    p.add_argument("store", help="s3://<data bucket> or a local directory holding index/")
    p.add_argument("--out", required=True, help="logs, per-region stats and the summary")
    p.add_argument("--scratch", required=True, help="local disk for the selected rows and the store (TBs)")
    p.add_argument("--tau", type=float, default=0.90)
    p.add_argument("--regions", nargs="+", help="only these regions (tests, trial runs)")
    p.add_argument("--select-only", action="store_true", help="stop after select (timing trials)")
    p.add_argument("--level", type=int, default=40)
    p.add_argument(
        "--layer-roots",
        nargs="+",
        help="prefixes holding l<level>-<year>/<build>/, first match per region and year (default: index/ only)",
    )
    p.add_argument("--coarse", type=int, default=1024)
    p.add_argument("--fine", type=int, default=256)
    p.add_argument("--dims", type=int, default=96)
    p.add_argument("--sample", type=int, default=8_000_000, help="trajectories to train PCA and k-means on")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--workers", type=int, default=max(1, cpus // 4), help="regions at once (processes)")
    p.add_argument("--threads", type=int, default=8, help="compute threads per region")
    p.add_argument("--io-threads", type=int, default=16, help="parallel S3 range reads per region")
    p.add_argument("--mem-frac", type=float, default=0.75)
    p.add_argument("--chunk", type=int, default=CHUNK, help=argparse.SUPPRESS)  # rows per thread task (tests)
    p.set_defaults(func=run_build)
