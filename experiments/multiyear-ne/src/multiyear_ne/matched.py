"""Per-year keyframe and full layers at the whole-history store's threshold, searched the same way as the store, for
the matched comparison (scripts/matched_compare.py; plan §4.1).

    uv run python -m multiyear_ne.matched build [--t 0.05]      # -> $EG_HIST/kf<100t>/, cut out of the t store

The whole-history store at t keeps every year of a cell whose largest change 1 - cos(v_Y, v_2025) exceeds t. The
per-year keyframe at the same worst case keeps year Y of a cell only when that year's own change exceeds t, so every
(cell, year) it keeps is in the store, and it is cut out of the store's files without reading the full layers again.
Layout ($EG_HIST/kf05 for t = 0.05):
  manifest.json            t, the store it was cut from, per region and year the cells kept and bytes
  <REGION>.<year>.ids.npy  uint64 [m_Y]     cells kept for year Y = 2017-2024, sorted by id
  <REGION>.<year>.npy      int8 [m_Y, 64]   their year-Y vectors, same order
2025 is the 2025 index build. A change ending in 2025, or the stand-in of a year a cell is not kept for, reads the
2025 vectors of the store's history cells (<store>/<REGION>.2025.npy, add-key): the keyframe's cells over all years
are exactly the store's history cells, so the same file serves both and is counted in both sizes.

Search, with the same rules as multiyear_ne.historystore (exact on the cells each layout holds, no cluster plan):
- **KeyframeStore.change** A -> B: a cell kept in neither year has its 2025 vector in both, so no change; the cells
  kept in A or B are scored on A and B, the year a cell is not kept for at its 2025 vector. Unlike the store, the
  two years hold different cells, so they are joined by cell id (a sorted union and searchsorted per part).
- **KeyframeStore.year** Y: as the store, with the cells kept for Y in place of all history cells.
- **FullExact**: every cell of the full layers, scored in both years and aligned through the row index (sorted ids
  -> rows): the exact answer both layouts approximate, and the time of an exhaustive scan.
"""

import argparse
import itertools
import json
import time
from pathlib import Path

import numpy as np

from earthgrep.aef import DIM, decode
from earthgrep.runlog import get_logger
from earthgrep_search.index import Build, load_build, resolve_build_dir
from earthgrep_search.sites import make_sites
from multiyear_ne import historystore as hs
from multiyear_ne.historystore import CHUNK, PART, TOP, HistoryStore, dot, query_vectors, rank_change, store_dir

log = get_logger("multiyear-ne")


def kf_dir(t: float) -> Path:
    return hs.HIST / f"kf{round(t * 100):02d}"


# ---- build --------------------------------------------------------------------------------------------------------


def build(t: float) -> Path:
    src = store_dir(t)
    manifest = json.loads((src / "manifest.json").read_text())
    if not manifest.get("key_copied"):
        raise SystemExit(f"{src}: run `multiyear_ne.historystore add-key --t {t}` first")
    out = kf_dir(t)
    out.mkdir(parents=True, exist_ok=True)
    kf: dict = {"t": t, "store": str(src), "years": manifest["years"], "key_layer": manifest["key_layer"],
                "key_build": manifest["key_build"], "regions": {}}  # fmt: skip
    for region in manifest["regions"]:
        t0 = time.time()
        h = np.load(src / f"{region}.ids.npy")
        key = np.load(src / f"{region}.{hs.KEY}.npy", mmap_mode="r")
        anywhere = np.zeros(len(h), bool)
        row: dict = {"history_cells": len(h), "kept": {}, "bytes": 0}
        for year in manifest["years"]:
            v = np.load(src / f"{region}.{year}.npy", mmap_mode="r")
            keep = []
            for i in range(0, len(h), CHUNK):
                j = min(len(h), i + CHUNK)
                c = np.einsum("ij,ij->i", decode(np.asarray(v[i:j])), decode(np.asarray(key[i:j])))
                keep.append(np.flatnonzero(1 - c > t) + i)  # the store's rule (maxchange > t), one year at a time
            keep = np.concatenate(keep)
            anywhere[keep] = True
            np.save(out / f"{region}.{year}.ids.npy", h[keep])
            np.save(out / f"{region}.{year}.npy", np.ascontiguousarray(v[keep]))
            row["kept"][year] = len(keep)
            row["bytes"] += (out / f"{region}.{year}.ids.npy").stat().st_size + (
                out / f"{region}.{year}.npy"
            ).stat().st_size
        if not anywhere.all():  # every history cell exceeds t in some year, so the keyframe holds it in that year
            raise SystemExit(f"{region}: {int((~anywhere).sum())} history cells kept in no year")
        kf["regions"][region] = row
        (out / "manifest.json").write_text(json.dumps(kf, indent=1))
        log.info("keyframe region", extra={"region": region, "cells": len(h), "bytes": row["bytes"],
                                          "s": round(time.time() - t0)})  # fmt: skip
    return out


# ---- keyframe search ----------------------------------------------------------------------------------------------


def _kf_change_part(
    store: str, kf: str, region: str, lo: int, hi: int, a: int, b: int, QA: np.ndarray, QB: np.ndarray, key: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Cells of one region with id in [lo, hi) kept in year a or b: (ids, QA . v_a, QB . v_b), the year a cell is
    not kept for at its 2025 vector (the store's key copy). Runs in a worker process."""

    bounds = np.array([lo, hi], np.uint64)  # not a Python list: uint64 against int64 compares as float64

    def kept(y: int) -> tuple[np.ndarray, np.ndarray]:
        ids = np.load(f"{kf}/{region}.{y}.ids.npy", mmap_mode="r")
        s, e = np.searchsorted(ids, bounds)
        return np.asarray(ids[s:e]), np.load(f"{kf}/{region}.{y}.npy", mmap_mode="r")[s:e]

    ids_a, v_a = kept(a)
    ids_b, v_b = kept(b) if b != key else (np.empty(0, np.uint64), None)
    u = ids_a if b == key else np.union1d(ids_a, ids_b)
    in_a, in_b = np.zeros(len(u), bool), np.zeros(len(u), bool)
    pa = np.searchsorted(u, ids_a)
    in_a[pa] = True
    pb = np.searchsorted(u, ids_b)
    in_b[pb] = True
    SA, SB = np.empty((len(u), len(QA)), np.float32), np.empty((len(u), len(QB)), np.float32)
    SA[pa] = dot(v_a, QA)
    if v_b is not None:
        SB[pb] = dot(v_b, QB)
    need = np.flatnonzero(~in_a | ~in_b)  # stand-ins: the 2025 vector, read from the store's key copy
    if len(need):
        h = np.load(f"{store}/{region}.ids.npy", mmap_mode="r")
        hs_, he = np.searchsorted(h, bounds)
        rows = np.searchsorted(np.asarray(h[hs_:he]), u[need]) + hs_
        kv = np.load(f"{store}/{region}.{key}.npy", mmap_mode="r")
        for i in range(0, len(need), CHUNK):
            n, r = need[i : i + CHUNK], rows[i : i + CHUNK]
            v = decode(np.asarray(kv[r]))
            na, nb = ~in_a[n], ~in_b[n]
            if na.any():
                SA[n[na]] = v[na] @ QA.T
            if nb.any():
                SB[n[nb]] = v[nb] @ QB.T
    return u, SA, SB


def _kf_year_part(kf: str, region: str, y: int, start: int, stop: int, Q: np.ndarray) -> np.ndarray:
    return dot(np.load(f"{kf}/{region}.{y}.npy", mmap_mode="r")[start:stop], Q)


class KeyframeStore(HistoryStore):
    """The keyframe cut out of a store (its manifest names the store); the store's 2025 build, history cells, key copy
    and process pool are reused."""

    def __init__(self, root: Path, processes: int | None = None) -> None:
        self.kf_root = Path(root)
        self.kf_manifest = json.loads((self.kf_root / "manifest.json").read_text())
        super().__init__(Path(self.kf_manifest["store"]), processes=processes)
        if not self.manifest.get("key_copied"):
            raise SystemExit("the keyframe reads the store's key copy; run historystore add-key")
        self.kept = {(r, y): np.load(self.kf_root / f"{r}.{y}.ids.npy", mmap_mode="r")
                     for r in self.regions for y in self.manifest["years"]}  # fmt: skip

    def change(
        self, q: np.ndarray, a: int, b: int, direction: str, line_a: float, line_b: float, regions: list[str],
        conditions: list[dict], k_sites: int, merge_m: float = 120.0, exclude: list | None = None,
    ) -> dict:  # fmt: skip
        t0 = time.perf_counter()
        on, where = query_vectors(q, a, b, conditions)
        at = {r: i for i, r in enumerate(self.key.regions)}
        futs = []
        for r in (r for r in regions if r in self.ids):
            h = self.ids[r]  # parts of PART history cells, split by id so both years' files cut at the same ids
            for i in range(0, len(h), PART):
                lo = int(h[i])
                hi = int(h[i + PART]) if i + PART < len(h) else int(h[-1]) + 1
                futs.append((r, self.pool.submit(_kf_change_part, str(self.root), str(self.kf_root), r, lo, hi, a, b,
                                                 on[a], on[b], hs.KEY)))  # fmt: skip
        parts = [(r, f.result()) for r, f in futs]
        ids = np.concatenate([p[0] for _, p in parts])
        reg = np.concatenate([np.full(len(p[0]), at[r], np.int16) for r, p in parts])
        S = {a: np.concatenate([p[1] for _, p in parts]), b: np.concatenate([p[2] for _, p in parts])}
        sites, stats = rank_change(ids, reg, self.key.regions, S, a, b, direction, line_a, line_b, where, conditions,
                                   k_sites, merge_m, exclude, "kf")  # fmt: skip
        stats |= {"ms": round((time.perf_counter() - t0) * 1e3, 1), "store_t": self.t}
        return {"sites": sites, "stats": stats}

    def year_cells(self, y: int, q: np.ndarray, regions: list[str]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        if y == hs.KEY:
            return np.empty(0, np.uint64), np.empty(0, np.int16), np.empty(0, np.float32)
        at = {r: i for i, r in enumerate(self.key.regions)}
        Q = np.atleast_2d(q).astype(np.float32)
        futs, ids, reg = [], [], []
        for r in (r for r in regions if r in self.ids):
            k = self.kept[(r, y)]
            ids.append(np.asarray(k))
            reg.append(np.full(len(k), at[r], np.int16))
            futs += [self.pool.submit(_kf_year_part, str(self.kf_root), r, y, i, min(len(k), i + PART), Q)
                     for i in range(0, len(k), PART)]  # fmt: skip
        s = [f.result() for f in futs]
        return (np.concatenate(ids), np.concatenate(reg),
                np.concatenate(s)[:, 0] if s else np.empty(0, np.float32))  # fmt: skip


# ---- full layers, exhaustive --------------------------------------------------------------------------------------


def _full_part(bin_path: str, offsets: np.ndarray, counts: np.ndarray, Q: np.ndarray) -> np.ndarray:
    """Q . v [n, k] of the listed clusters of one region's .bin, in file order."""
    mm = np.memmap(bin_path, dtype=np.uint8, mode="r")
    out = [dot(mm[o : o + n * DIM].view(np.int8).reshape(n, DIM), Q)
           for o, n in zip(offsets.tolist(), counts.tolist(), strict=True) if n]  # fmt: skip
    return np.concatenate(out) if out else np.empty((0, len(Q)), np.float32)


class FullExact:
    """Every cell of the full l40-<year> layers, scored exactly; shares a store's process pool and row index."""

    def __init__(self, store: HistoryStore) -> None:
        self.store, self.pool, self.rowidx = store, store.pool, store.rowidx
        self.builds: dict[int, Build] = {}

    def build(self, y: int) -> Build:
        if y not in self.builds:
            self.builds[y] = load_build(resolve_build_dir(hs.INDEX, f"l40-{y}"), f"l40-{y}")
        return self.builds[y]

    def scores(self, y: int, Q: np.ndarray, regions: list[str]) -> dict[str, tuple[np.ndarray, np.ndarray]]:
        """Per region (sorted ids, Q . v_y [n, k] in that order)."""
        b = self.build(y)
        futs = {}
        for r in regions:
            ri = b.regions.index(r)
            offs, cnt = b.offsets[ri], b.counts[ri]
            bounds = np.searchsorted(np.cumsum(cnt), np.arange(PART, int(cnt.sum()), PART))  # ~PART cells a part
            cuts = [0, *sorted(set((bounds + 1).tolist())), len(cnt)]
            futs[r] = [self.pool.submit(_full_part, str(b.path / f"{r}.bin"), offs[c0:c1], cnt[c0:c1], Q)
                       for c0, c1 in itertools.pairwise(cuts) if c1 > c0]  # fmt: skip
        out = {}
        for r, fs in futs.items():
            s = np.concatenate([f.result() for f in fs])
            ids, rows = self.rowidx.get(b, b.regions.index(r))
            out[r] = (np.asarray(ids), s[np.asarray(rows)])
        return out

    def change(
        self, q: np.ndarray, a: int, b: int, direction: str, line_a: float, line_b: float, regions: list[str],
        conditions: list[dict], k_sites: int, merge_m: float = 120.0, exclude: list | None = None,
    ) -> dict:  # fmt: skip
        t0 = time.perf_counter()
        on, where = query_vectors(q, a, b, conditions)
        regs = [r for r in regions if r in self.store.key.regions]
        per = {y: self.scores(y, Q, regs) for y, Q in on.items()}
        for r in regs:
            if not np.array_equal(per[a][r][0], per[b][r][0]):
                raise SystemExit(f"{r}: cell ids differ between {a} and {b}")
        at = {r: i for i, r in enumerate(self.store.key.regions)}
        ids = np.concatenate([per[a][r][0] for r in regs])
        reg = np.concatenate([np.full(len(per[a][r][0]), at[r], np.int16) for r in regs])
        S = {y: np.concatenate([per[y][r][1] for r in regs]) for y in on}
        sites, stats = rank_change(ids, reg, self.store.key.regions, S, a, b, direction, line_a, line_b, where,
                                   conditions, k_sites, merge_m, exclude, "exact")  # fmt: skip
        stats |= {"ms": round((time.perf_counter() - t0) * 1e3, 1)}
        return {"sites": sites, "stats": stats}

    def year(
        self, q: np.ndarray, y: int, regions: list[str], k_sites: int, merge_m: float = 120.0,
        exclude: list | None = None, q_key: np.ndarray | None = None,  # unused: no stand-ins here
    ) -> dict:  # fmt: skip
        t0 = time.perf_counter()
        q = (np.asarray(q, np.float32) / np.linalg.norm(q)).astype(np.float32)
        regs = [r for r in regions if r in self.store.key.regions]
        per = self.scores(y, q[None, :], regs)
        s = np.concatenate([per[r][1][:, 0] for r in regs])
        ids = np.concatenate([per[r][0] for r in regs])
        reg = np.concatenate([np.full(len(per[r][0]), i, np.int16) for i, r in enumerate(regs)])
        top = np.argpartition(-s, min(TOP, len(s) - 1))[:TOP]
        names = [regs[i] for i in reg[top].tolist()]
        sites = make_sites(s[top], ids[top], names, k_sites=k_sites, merge_m=merge_m, exclude=exclude or [],
                           layer="exact")  # fmt: skip
        return {"sites": sites, "stats": {"cells_scored": len(s), "ms": round((time.perf_counter() - t0) * 1e3, 1)}}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("step", choices=["build"])
    p.add_argument("--t", type=float, default=0.05)
    print(build(p.parse_args().t))


if __name__ == "__main__":
    main()
