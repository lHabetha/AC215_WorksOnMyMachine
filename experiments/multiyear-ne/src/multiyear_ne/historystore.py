"""Whole-history store (plan §4.1, Linus's proposal of 31 Oct): stable cells keep only 2025, changed cells keep every
year, and search reads that layout directly.

    uv run python -m multiyear_ne.historystore build [--t 0.05] [--regions US-RI ...]   # -> $EG_HIST/t<100t>/
    uv run python -m multiyear_ne.historystore add-key [--t 0.05]    # the history cells' 2025 vectors as a 9th file

Layout ($EG_HIST, default /data/hist; one directory per threshold t, e.g. t05 for 0.05):
  manifest.json            t, years, the 2025 build id it pairs with, per region cells / history cells / bytes
  <REGION>.ids.npy         uint64 [m]     the region's history cells (max change > t), sorted by id
  <REGION>.maxchange.npy   float16 [m]    max over 2017-2024 of 1 - cos(v_Y, v_2025); filter it for a stricter t
  <REGION>.<year>.npy      int8 [m, 64]   their vectors in year Y = 2017-2024, same order (year-major: one year is
                                          one contiguous array, which is what a scan reads)
  <REGION>.2025.npy        int8 [m, 64]   optional (add-key): their 2025 vectors, copied from the 2025 build so a
                                          change ending in 2025 reads one more file instead of 37 M random rows
Stable cells and every cell's 2025 vector are the 2025 index build itself, not copied; a history cell's 2025 vector
is read from it through the search service's row index (earthgrep_search.change.RowIndex). New England at t = 0.05:
34 % of the cells have history, 41 % of the nine years' storage (multiyear_ne.history, run 20261101T010938Z-4cbe0367).

Search on the store (HistoryStore):
- **change** between A and B (gained or lost, with optional conditions as in /v1/change): a stable cell has the same
  stand-in in every year, so only history cells can have changed. q (and the condition vectors) are scored on every
  history cell in A and B, exactly; cells pass the lines and conditions, are ranked by the change and merged into
  sites (earthgrep_search.sites). No cluster plan, no candidate cap.
- **one year** Y < 2025: the 2025 build scanned with the cluster plan as /v1/search does (stable cells at their 2025
  vector), minus the history cells, merged with the history cells scored on year Y.
"""

import argparse
import json
import os
import time
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

import numpy as np

from earthgrep.aef import decode
from earthgrep.runlog import get_logger
from earthgrep_search.change import RowIndex, scores_of
from earthgrep_search.index import BLAS_ENV, Build, Scanner, load_build, merge_top, plan, resolve_build_dir
from earthgrep_search.sites import make_sites
from multiyear_ne.layers import INDEX, NE, WORK, YEARS, Shard

log = get_logger("multiyear-ne")
HIST = Path(os.environ.get("EG_HIST", "/data/hist"))
CACHE = Path(os.environ.get("EG_CHANGE_CACHE", str(WORK.parent / "change-cache"))) / "rowidx"
KEY, OLD = YEARS[-1], YEARS[:-1]
CHUNK = 1 << 21  # cells decoded per step
PART = 1 << 22  # cells per worker task
TOP = 20_000  # best cells kept before merging into sites (the search service's default)
TOP_CHANGE = 50_000  # cells with the largest change merged into sites (EARTHGREP_CHANGE_TOP_CELLS)
FRAC, MIN_CELLS = 0.004, 655_360  # /v1/search's scan rule for the 2025 part of a one-year search


def store_dir(t: float) -> Path:
    return HIST / f"t{round(t * 100):02d}"


# ---- build --------------------------------------------------------------------------------------------------------


def build_region(region: str, t: float, out: Path) -> dict:
    """Two passes over the eight older years: cos to 2025 per cell, then the history cells' vectors per year."""
    ids, key = Shard(KEY, region).sorted()
    n = len(ids)
    worst = np.ones(n, np.float32)
    for year in OLD:
        y_ids, vecs = Shard(year, region).sorted()
        if not np.array_equal(y_ids, ids):
            raise SystemExit(f"{region} {year}: cell ids differ from {KEY}; run multiyear_ne.check")
        for i in range(0, n, CHUNK):
            c = np.einsum("ij,ij->i", decode(vecs[i : i + CHUNK]), decode(key[i : i + CHUNK]))
            np.minimum(worst[i : i + CHUNK], c, out=worst[i : i + CHUNK])
        del vecs
    del key
    maxchange = 1 - worst
    keep = np.flatnonzero(maxchange > t)
    np.save(out / f"{region}.ids.npy", ids[keep])
    np.save(out / f"{region}.maxchange.npy", maxchange[keep].astype(np.float16))
    for year in OLD:
        _, vecs = Shard(year, region).sorted()
        np.save(out / f"{region}.{year}.npy", np.ascontiguousarray(vecs[keep]))
        del vecs
    size = sum(f.stat().st_size for f in out.glob(f"{region}.*.npy"))
    return {"cells": n, "history_cells": len(keep), "bytes": size}


def add_key(t: float) -> None:
    """Copy each region's history cells' 2025 vectors out of the 2025 build (the same order as <REGION>.ids.npy)."""
    out = store_dir(t)
    manifest = json.loads((out / "manifest.json").read_text())
    for region in manifest["regions"]:
        hist = np.load(out / f"{region}.ids.npy")
        ids, key = Shard(KEY, region).sorted()
        pos = np.searchsorted(ids, hist)
        if not np.array_equal(ids[pos], hist):
            raise SystemExit(f"{region}: history cells missing from the 2025 build")
        np.save(out / f"{region}.{KEY}.npy", np.ascontiguousarray(key[pos]))
        log.info("history store key", extra={"region": region, "cells": len(hist)})
    manifest["key_copied"] = True
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))


def build(t: float, regions: list[str]) -> Path:
    out = store_dir(t)
    out.mkdir(parents=True, exist_ok=True)
    key = load_build(resolve_build_dir(INDEX, f"l40-{KEY}"), f"l40-{KEY}")
    manifest: dict = {"t": t, "years": list(OLD), "key_layer": f"l40-{KEY}", "key_build": key.build_id, "regions": {}}
    for region in regions:
        t0 = time.time()
        manifest["regions"][region] = build_region(region, t, out)
        (out / "manifest.json").write_text(json.dumps(manifest, indent=1))  # after every region: a partial store opens
        log.info("history store region", extra={"region": region, **manifest["regions"][region],
                                               "s": round(time.time() - t0)})  # fmt: skip
    return out


# ---- search -------------------------------------------------------------------------------------------------------


def _score_part(path: str, start: int, stop: int, rows: np.ndarray | None, Q: np.ndarray) -> np.ndarray:
    """q . v for rows [start, stop) of one region-year file (or the listed rows of it), in a worker process."""
    v = np.load(path, mmap_mode="r")
    out = []
    for i in range(start, stop, CHUNK):
        j = min(stop, i + CHUNK)
        block = v[rows[i:j]] if rows is not None else v[i:j]
        out.append(decode(np.asarray(block)) @ Q.T)
    return np.concatenate(out).astype(np.float32) if out else np.empty((0, len(Q)), np.float32)


class HistoryStore:
    """One store directory, its 2025 build and a process pool. `t` above the store's own threshold keeps only cells
    whose max change exceeds it (a smaller store from the same files)."""

    def __init__(self, root: Path, t: float | None = None, processes: int | None = None) -> None:
        self.root = Path(root)
        self.manifest = json.loads((self.root / "manifest.json").read_text())
        self.t = max(t or 0.0, self.manifest["t"])
        self.key: Build = load_build(resolve_build_dir(INDEX, self.manifest["key_layer"]), self.manifest["key_layer"])
        if self.key.build_id != self.manifest["key_build"]:
            raise SystemExit(f"store pairs with {self.manifest['key_build']}, index has {self.key.build_id}")
        self.regions = [r for r in self.manifest["regions"] if r in self.key.regions]
        self.ids: dict[str, np.ndarray] = {}
        self.rows: dict[str, np.ndarray | None] = {}
        for r in self.regions:
            ids = np.load(self.root / f"{r}.ids.npy", mmap_mode="r")
            if self.t > self.manifest["t"]:
                rows = np.flatnonzero(np.load(self.root / f"{r}.maxchange.npy") > self.t)
                self.ids[r], self.rows[r] = np.asarray(ids[rows]), rows
            else:
                self.ids[r], self.rows[r] = np.asarray(ids), None
        self.processes = processes or os.cpu_count() or 1
        for var in BLAS_ENV:
            os.environ.setdefault(var, "1")
        self.pool = ProcessPoolExecutor(self.processes, mp_context=get_context("spawn"))
        self.rowidx = RowIndex(CACHE)
        self.scanner = Scanner(self.key, self.processes, pool=self.pool)

    def cells(self, regions: list[str]) -> tuple[np.ndarray, list[str]]:
        regs = [r for r in regions if r in self.ids]
        return np.concatenate([self.ids[r] for r in regs]), [r for r in regs for _ in range(len(self.ids[r]))]

    def scores(self, year: int, Q: np.ndarray, regions: list[str]) -> np.ndarray:
        """Q . v_year [m, k] for the history cells of `regions`, in self.cells(regions) order."""
        Q = np.atleast_2d(Q).astype(np.float32)
        if year == KEY and not self.manifest.get("key_copied"):
            ids, names = self.cells(regions)
            s, found = scores_of(self.key, self.rowidx, Q, ids, names, self.pool, self.processes)
            if not found.all():
                raise SystemExit(f"{int((~found).sum())} history cells missing from the 2025 build")
            return np.atleast_2d(s.T).T if s.ndim == 1 else s
        futs = []
        for r in (r for r in regions if r in self.ids):
            rows = self.rows[r]
            n = len(self.ids[r])
            path = str(self.root / f"{r}.{year}.npy")
            futs += [self.pool.submit(_score_part, path, i, min(n, i + PART), rows, Q) for i in range(0, n, PART)]
        parts = [f.result() for f in futs]
        return np.concatenate(parts) if parts else np.empty((0, len(Q)), np.float32)

    def change(
        self, q: np.ndarray, a: int, b: int, direction: str, line_a: float, line_b: float, regions: list[str],
        conditions: list[dict], k_sites: int, merge_m: float = 120.0, exclude: list | None = None,
    ) -> dict:  # fmt: skip
        """/v1/change on the store: same request fields, same response shape (sites with change, score_from,
        score_to, conditions; stats)."""
        t0 = time.perf_counter()
        ids, names = self.cells(regions)
        on = {a: [q], b: [q]}
        where: list[tuple[int, int]] = []  # per condition: (year, column)
        for c in conditions:
            y = a if c["layer"] == "from" else b
            where.append((y, len(on[y])))
            on[y].append(np.asarray(c["vector"], np.float32) / np.linalg.norm(c["vector"]))
        S = {y: self.scores(y, np.stack(v), regions) for y, v in on.items()}
        sa, sb = S[a][:, 0], S[b][:, 0]
        if direction == "gained":
            keep, delta = (sb >= line_b) & (sa < line_a), sb - sa
        else:
            keep, delta = (sa >= line_a) & (sb < line_b), sa - sb
        below = int(keep.sum())
        cond = np.stack([S[y][:, j] for y, j in where], axis=1) if where else np.empty((len(ids), 0), np.float32)
        for k, c in enumerate(conditions):
            if c.get("min") is not None:
                keep &= cond[:, k] >= c["min"]
            if c.get("max") is not None:
                keep &= cond[:, k] < c["max"]
        idx = np.flatnonzero(keep)
        idx = idx[np.argsort(-delta[idx], kind="stable")][:TOP_CHANGE]
        sites = make_sites(delta[idx], ids[idx], [names[i] for i in idx.tolist()], k_sites=k_sites, merge_m=merge_m,
                           exclude=exclude or [], layer="hist")  # fmt: skip
        at = {int(i): n for n, i in enumerate(ids[idx].tolist())}
        for s in sites:
            n = idx[at[int(s["site_id"].split(":")[1])]]
            s["change"] = s.pop("similarity")
            s["score_from"], s["score_to"] = round(float(sa[n]), 6), round(float(sb[n]), 6)
            s["conditions"] = [round(float(x), 6) for x in cond[n]]
        stats = {"history_cells": len(ids), "below_line": below, "kept": int(keep.sum()),
                 "ms": round((time.perf_counter() - t0) * 1e3, 1), "store_t": self.t}  # fmt: skip
        return {"sites": sites, "stats": stats}

    def year(
        self, q: np.ndarray, y: int, regions: list[str], k_sites: int, merge_m: float = 120.0,
        exclude: list | None = None,
    ) -> dict:  # fmt: skip
        """/v1/search of one older year on the store: stable cells from the 2025 build (cluster plan), history cells
        from their year-Y vectors."""
        t0 = time.perf_counter()
        q = (np.asarray(q, np.float32) / np.linalg.norm(q)).astype(np.float32)
        reg = self.key.region_index(regions)
        p = plan(self.key, q, reg, FRAC, MIN_CELLS)
        ((s_k, id_k, r_k),), _ = self.scanner.run(p, q[None, :], 2 * TOP)
        ids, names = self.cells(regions)
        order = np.argsort(ids)
        sorted_ids = ids[order]
        pos = np.minimum(np.searchsorted(sorted_ids, id_k), max(len(sorted_ids) - 1, 0))
        stable = sorted_ids[pos] != id_k if len(sorted_ids) else np.ones(len(id_k), bool)
        s_h = self.scores(y, q, regions)[:, 0] if len(ids) else np.empty(0, np.float32)
        top_h = np.argsort(-s_h, kind="stable")[:TOP]
        name_idx = {r: i for i, r in enumerate(self.key.regions)}
        r_h = np.array([name_idx[names[i]] for i in top_h.tolist()], np.int16)
        s, cid, rg = merge_top([(s_k[stable], id_k[stable], r_k[stable]), (s_h[top_h], ids[top_h], r_h)], TOP)
        sites = make_sites(s, cid, [self.key.regions[i] for i in rg.tolist()], k_sites=k_sites, merge_m=merge_m,
                           exclude=exclude or [], layer="hist")  # fmt: skip
        stats = {"cells_scanned": p.cells + len(ids), "history_cells": len(ids),
                 "ms": round((time.perf_counter() - t0) * 1e3, 1), "store_t": self.t}  # fmt: skip
        return {"sites": sites, "stats": stats}

    def close(self) -> None:
        self.pool.shutdown(cancel_futures=True)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("step", choices=["build", "add-key"])
    p.add_argument("--t", type=float, default=0.05)
    p.add_argument("--regions", nargs="+", default=list(NE))
    args = p.parse_args()
    if args.step == "add-key":
        add_key(args.t)
    else:
        print(build(args.t, args.regions))


if __name__ == "__main__":
    main()
