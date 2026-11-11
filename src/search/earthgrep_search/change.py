"""Change search: cells that became like the query between two layers, or stopped being like it.

Method (docs/multiyear-new-england.md §4; evaluated in experiments/multiyear-ne, plan §6.5 and §6.8): with the same
query vector q in both years, a cell **became X** between `from` and `to` when q · v_to >= line_to (X in the later
year), q · v_from < line_from (not X in the earlier one), ranked by q · v_to - q · v_from. **Stopped being X** is the
mirror image. The lines are the "is X" thresholds of each year, which the caller calibrates on its seeds (the
experiment used the 10th percentile of the seeds' own cell scores in that year).

How it runs:
1. **Anchor scan.** The year where the cell must be X (`to` for gained, `from` for lost) is scanned like /v1/search
   (plan + Scanner), but keeping every cell above that year's line instead of a fixed number. The candidates are not
   only the best cells: in the evaluation (New England, solar, 2018 -> 2023) the top 100 sites' peak cells sat at
   ranks up to 4.5 M of 4.6 M cells above the line. Scanning the nearest 10 % of the clusters found 96 % of the
   candidates and the same top 100 sites; 3 % found 42 %.
2. **Join.** The candidates' vectors in the other year are read by cell id, through a per-region lookup of sorted
   ids -> row in the .bin (RowIndex, built on first use and kept on disk), split over the scan processes. Both
   layers must be on local disk. New England 2018 -> 2023 (4.5 M candidates): scan 2.1 s, join 4.0 s in one
   process.
3. **Conditions** (optional). Each one is another vector with a min and/or max score in one of the two years, e.g.
   "was farmland in 2020" for "farmland converted to solar since 2020": farm_q · v_2020 >= farm line. A condition on
   the joined year costs one more dot product per cell in the join; one on the anchor year reads the anchor vectors
   of the cells left after the line test (a second join, on fewer cells).
4. **Rank.** Candidates that fail the other year's line or a condition are dropped; the rest are ranked by the score
   change and merged into sites (earthgrep_search.sites, the same rule as /v1/search).
"""

import threading
import time
from concurrent.futures import Future, ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np

from earthgrep.aef import DIM, decode
from earthgrep.runlog import get_logger
from earthgrep_search.index import ROW_BYTES, Build, Scanner, plan

log = get_logger("search")
GATHER_ROWS = 1 << 16  # cells read per fancy-index gather (64 x 8-byte offsets each: 32 MiB of index arrays)


class RowIndex:
    """Per (build, region): the region's cell ids sorted, and each one's row in the .bin (rows count cells in file
    order, cluster after cluster). Built on first use from the .bin's id blocks (one pass over the ids, then a sort:
    ~10 s for 53 M cells) and saved as <cache>/<layer>/<build_id>/<region>.{ids,rows}.npy, memory-mapped after."""

    def __init__(self, cache: Path) -> None:
        self.cache = Path(cache)
        self.lock = threading.Lock()
        self.loaded: dict[tuple[str, str, str], tuple[Path, Path]] = {}

    def get(self, build: Build, r: int) -> tuple[np.ndarray, np.ndarray]:
        f_ids, f_rows = self.files(build, r)
        return np.load(f_ids, mmap_mode="r"), np.load(f_rows, mmap_mode="r")

    def files(self, build: Build, r: int) -> tuple[Path, Path]:
        """(sorted ids .npy, rows .npy) of a region, built first if missing."""
        key = (build.layer, build.build_id, build.regions[r])
        with self.lock:
            if key not in self.loaded:
                self.loaded[key] = self._build(build, r)
            return self.loaded[key]

    def _build(self, build: Build, r: int) -> tuple[Path, Path]:
        d = self.cache / build.layer / build.build_id
        f_ids, f_rows = d / f"{build.regions[r]}.ids.npy", d / f"{build.regions[r]}.rows.npy"
        if not (f_ids.is_file() and f_rows.is_file()):
            t0 = time.time()
            ids = region_ids(build, r)
            order = np.argsort(ids, kind="stable")
            d.mkdir(parents=True, exist_ok=True)
            for f, a in ((f_rows, order.astype(np.uint32)), (f_ids, ids[order])):  # ids last: it marks completion
                tmp = f.with_suffix(".tmp.npy")
                np.save(tmp, a)
                tmp.replace(f)
            log.info(
                "row index built",
                extra={"layer": build.layer, "region": build.regions[r], "cells": len(ids), "s": time.time() - t0},
            )
        return f_ids, f_rows


def region_ids(build: Build, r: int) -> np.ndarray:
    """Every cell id of a region in file order (each cluster's id block follows its vectors)."""
    mm = np.memmap(build.path / f"{build.regions[r]}.bin", dtype=np.uint8, mode="r")
    parts = [
        mm[o + n * DIM : o + n * ROW_BYTES].view("<u8")
        for o, n in zip(build.offsets[r].tolist(), build.counts[r].tolist(), strict=True)
        if n
    ]
    return np.concatenate(parts).astype(np.uint64) if parts else np.empty(0, np.uint64)


def read_rows(build: Build, r: int, rows: np.ndarray) -> np.ndarray:
    """int8 vectors [n, 64] of the given rows of region r."""
    return gather(build.path / f"{build.regions[r]}.bin", build.offsets[r], build.counts[r], rows)


def gather(bin_path: Path, offsets: np.ndarray, counts: np.ndarray, rows: np.ndarray) -> np.ndarray:
    """int8 vectors [n, 64] of rows (file order) of one region's .bin, given its per-cluster offsets and counts."""
    starts = np.concatenate([[0], np.cumsum(counts)[:-1]])
    c = np.searchsorted(starts, rows, side="right") - 1
    byte = offsets[c] + (rows - starts[c]) * DIM
    mm = np.memmap(bin_path, dtype=np.uint8, mode="r")
    out = np.empty((len(rows), DIM), np.int8)
    for i in range(0, len(rows), GATHER_ROWS):
        b = byte[i : i + GATHER_ROWS]
        out[i : i + GATHER_ROWS] = mm[b[:, None] + np.arange(DIM)].view(np.int8)
    return out


def join_part(
    bin_path: str, offsets: np.ndarray, counts: np.ndarray, f_ids: str, f_rows: str, ids: np.ndarray, Q: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """One piece of the join (runs in a scan process): (v · Q.T [found, m] of the ids found, found mask)."""
    sorted_ids, rows = np.load(f_ids, mmap_mode="r"), np.load(f_rows, mmap_mode="r")
    if not len(sorted_ids):
        return np.empty((0, len(Q)), np.float32), np.zeros(len(ids), bool)
    pos = np.minimum(np.searchsorted(sorted_ids, ids), len(sorted_ids) - 1)
    hit = sorted_ids[pos] == ids
    vec = gather(Path(bin_path), offsets, counts, np.asarray(rows[pos[hit]], np.int64))
    return (decode(vec) @ Q.T).astype(np.float32), hit


def scores_of(
    build: Build,
    rowidx: RowIndex,
    q: np.ndarray,
    ids: np.ndarray,
    regions: list[str],
    pool: ProcessPoolExecutor | None = None,
    parts: int = 1,
) -> tuple[np.ndarray, np.ndarray]:
    """q · v of each cell id in `build` (regions[i] names the cell's region), split into about `parts` pieces over
    `pool` (None = in this process). q is one vector [64] (scores [n]) or several [m, 64] (scores [n, m]). Returns
    (scores, found); cells the build does not hold (another region or a different grid) get found = False and NaN."""
    Q = np.atleast_2d(q).astype(np.float32)
    s = np.full((len(ids), len(Q)), np.nan, np.float32)
    found = np.zeros(len(ids), bool)
    names = np.asarray(regions)
    per_part = max(1, -(-len(ids) // max(1, parts)))
    jobs: list[tuple[np.ndarray, Future | tuple[np.ndarray, np.ndarray]]] = []
    for name in np.unique(names).tolist():
        if name not in build.regions:
            continue
        r = build.regions.index(name)
        f_ids, f_rows = rowidx.files(build, r)
        sel = np.flatnonzero(names == name)
        for chunk in np.array_split(sel, -(-len(sel) // per_part)):
            args = (str(build.path / f"{name}.bin"), build.offsets[r], build.counts[r], str(f_ids), str(f_rows))
            args += (ids[chunk], Q)
            jobs.append((chunk, pool.submit(join_part, *args) if pool else join_part(*args)))
    for chunk, job in jobs:
        sc, hit = job.result() if isinstance(job, Future) else job
        s[chunk[hit]] = sc
        found[chunk[hit]] = True
    return (s[:, 0] if q.ndim == 1 else s), found


@dataclass(frozen=True)
class Condition:
    """Another concept's score in one of the two years must be >= min and/or < max (unit vector)."""

    vector: np.ndarray
    layer: Literal["from", "to"]
    min: float | None = None
    max: float | None = None

    def passes(self, s: np.ndarray) -> np.ndarray:
        ok = ~np.isnan(s)
        if self.min is not None:
            ok &= s >= self.min
        if self.max is not None:
            ok &= s < self.max
        return ok


@dataclass
class ChangeResult:
    ids: np.ndarray  # uint64, kept cells, best change first
    regions: list[str]
    change: np.ndarray  # float32, s_to - s_from (gained) or s_from - s_to (lost)
    score_from: np.ndarray
    score_to: np.ndarray
    conditions: np.ndarray  # float32 [n, len(conditions)], each condition's score
    stats: dict


def change_search(
    anchor: tuple[Build, Scanner],
    other: Build,
    rowidx: RowIndex,
    q: np.ndarray,
    regions: list[str],
    *,
    direction: str,
    line_from: float,
    line_to: float,
    scan_fraction: float,
    min_cells: int,
    max_cells: int,
    top_cells: int,
    conditions: tuple[Condition, ...] = (),
    rank: str = "change",
) -> ChangeResult:
    """Anchor scan above its line, join the other layer by cell id, keep cells below the other line that meet every
    condition, rank by change (or, rank="thing", by the anchor score). `anchor` is the `to` layer for direction
    "gained" and the `from` layer for "lost"."""
    build, scanner = anchor
    gained = direction == "gained"
    line_anchor, line_other = (line_to, line_from) if gained else (line_from, line_to)
    t0 = time.perf_counter()
    reg = build.region_index(regions)
    p = plan(build, q, reg, scan_fraction, min_cells)
    ((s_anchor, ids, reg_idx),), scan_stats = scanner.run(p, q[None, :], max_cells, floor=line_anchor)
    reg_names = [build.regions[i] for i in reg_idx.tolist()]
    t1 = time.perf_counter()
    other_side, anchor_side = ("from", "to") if gained else ("to", "from")
    on_other = [i for i, c in enumerate(conditions) if c.layer == other_side]
    on_anchor = [i for i, c in enumerate(conditions) if c.layer == anchor_side]
    Q = np.stack([q, *(conditions[i].vector for i in on_other)])
    S, found = scores_of(other, rowidx, Q, ids, reg_names, scanner.pool, scanner.processes)
    s_other = S[:, 0]
    keep = found & (s_other < line_other)
    below_line = int(keep.sum())
    cond = np.full((len(ids), len(conditions)), np.nan, np.float32)
    for j, i in enumerate(on_other):
        cond[:, i] = S[:, 1 + j]
        keep &= conditions[i].passes(cond[:, i])
    if on_anchor:
        sel = np.flatnonzero(keep)
        Qa = np.stack([conditions[i].vector for i in on_anchor])
        Sa, fa = scores_of(build, rowidx, Qa, ids[sel], [reg_names[i] for i in sel], scanner.pool, scanner.processes)
        keep[sel] &= fa
        for j, i in enumerate(on_anchor):
            cond[sel, i] = Sa[:, j]
            keep[sel] &= conditions[i].passes(Sa[:, j])
    t2 = time.perf_counter()
    delta = s_anchor - s_other  # s_to - s_from when gained, s_from - s_to when lost
    k = np.flatnonzero(keep)
    key = s_anchor if rank == "thing" else delta
    k = k[np.lexsort((ids[k], -key[k]))][:top_cells]
    s_from, s_to = (s_other, s_anchor) if gained else (s_anchor, s_other)
    stats = {
        "mode": "exact" if p.exact else "clusters",
        "regions": [build.regions[r] for r in reg],
        "clusters_probed": len(p.clusters),
        "cells_scanned": p.cells,
        "candidates": len(ids),
        "capped": len(ids) >= max_cells,
        "joined": int(found.sum()),
        "below_line": below_line,
        "kept": int(keep.sum()),
        "scan_ms": round((t1 - t0) * 1e3, 1),
        "join_ms": round((t2 - t1) * 1e3, 1),
        "processes": scan_stats["processes"],
        "rank": rank,
    }
    return ChangeResult(
        ids=ids[k],
        regions=[reg_names[i] for i in k.tolist()],
        change=delta[k].astype(np.float32),
        score_from=s_from[k].astype(np.float32),
        score_to=s_to[k].astype(np.float32),
        conditions=cond[k],
        stats=stats,
    )
