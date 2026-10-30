"""The v2 scan (search agent v2, P16 / P17): the scan rule, up to 500 places, best cells per place.

The MS2 path (index.plan + Scanner.run + sites.make_sites, the scan_fraction / min_cells rule) is untouched; v2
requests come here. Differences:

- Budget: earthgrep.search_v2.scan_cells(rule, cells in scope, n): base = max(0.6 % of the scope, n), lr = max(base,
  min(4 %, 400 M)); n is the service's setting (EARTHGREP_SCAN_N_CELLS, set by E1), never the caller's.
- Scope: index regions with their cells per cluster (polygon masks come with P21). Clusters are ranked by centroid
  score and taken until the scope's cells in them reach the budget.
- Every kept cell carries the byte offset of its vector, so the best cells per place come back with their vectors
  (P17) without a second lookup; `cache` keeps them for LR (P35).

`find_sites()` is the one entry point: /v1/search uses it, and LR (agent 4) calls it with its own direction and
`extra_clusters` (the clusters of the yes cells), adding the bias with `score_offset`.
"""

import math
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from earthgrep.aef import DIM, decode
from earthgrep.search_v2 import ScanRule, scan_cells
from earthgrep_search.index import Build, Plan, Scanner, _chunks, _file, _prefetch, init_worker, split
from earthgrep_search.sites import cell_centres, make_sites

MAX_BEST_CELLS = 10


@dataclass(frozen=True)
class Scope:
    """What a v2 scan may read: regions (indices into build.regions) and the scope's cells per cluster in each."""

    regions: list[int]
    counts: np.ndarray = field(repr=False)  # int64 [len(regions), k]
    scope_id: str | None = None

    @property
    def cells(self) -> int:
        return int(self.counts.sum())


def region_scope(build: Build, regions: list[int]) -> Scope:
    return Scope(regions=list(regions), counts=build.counts[regions])


def plan_scope(build: Build, rank: np.ndarray, scope: Scope, cells: int, extra_clusters: Sequence[int] = ()) -> Plan:
    """Clusters best-first by centroid score (rank = the query direction) until the scope's cells in them reach
    `cells`, plus `extra_clusters`. Plan.total = cells in scope; cells >= total is an exact scan of the scope."""
    per_cluster = scope.counts.sum(axis=0)
    total = int(per_cluster.sum())
    if cells >= total:
        clusters = np.flatnonzero(per_cluster)
    else:
        order = np.argsort(-(build.centroids @ np.asarray(rank, np.float32)), kind="stable")
        cum = np.cumsum(per_cluster[order])
        clusters = order[: int(np.searchsorted(cum, cells)) + 1]
    if len(extra_clusters):
        extra = np.asarray(extra_clusters, np.int64)
        extra = extra[(per_cluster[extra] > 0) & ~np.isin(extra, clusters)]
        clusters = np.concatenate([clusters, np.unique(extra)])
    return Plan(scope.regions, clusters, int(per_cluster[clusters].sum()), cells, total)


def scope_pieces(build: Build, p: Plan, scope: Scope, max_rows: int) -> np.ndarray:
    """Work rows (region, block offset, n_c, j0, j1) sorted by (region, offset), as index.pieces, for the scope's
    clusters; clusters larger than max_rows are split."""
    rows = []
    cl = np.sort(p.clusters)
    for i, r in enumerate(p.regions):
        n = build.counts[r, cl]
        keep = scope.counts[i, cl] > 0
        off, cnt = build.offsets[r, cl[keep]], n[keep]
        for o, c in zip(off.tolist(), cnt.tolist(), strict=True):
            for j0 in range(0, c, max_rows):
                rows.append((r, o, c, j0, min(c, j0 + max_rows)))
    return np.array(rows, dtype=np.int64).reshape(-1, 5)


# ---- in the scan processes ----


def scan_scope(
    work: np.ndarray, Q: np.ndarray, top: int, chunk_rows: int, source: tuple[str, tuple[str, ...]]
) -> list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
    """index.scan for v2 work rows. Q [m, 64] float32 (any length: LR passes its weights). source = (build path,
    regions). Returns per query (scores, cell ids, region index, vector byte offset), best first."""
    init_worker(*source)
    m = len(Q)
    best = [(np.empty(0, np.float32), np.empty((0, 3), np.int64)) for _ in range(m)]  # loc: region, vec off, id off
    chunks = _chunks(work, chunk_rows)
    for i, ch in enumerate(chunks):
        if i + 1 < len(chunks):
            _prefetch(chunks[i + 1])
        vecs, locs = [], []
        for r, off, n, a, b in ch.tolist():
            j = np.arange(a, b, dtype=np.int64)
            vecs.append(np.asarray(_file(r)[0][off + a * DIM : off + b * DIM]).view(np.int8).reshape(-1, DIM))
            locs.append(np.stack([np.full(len(j), r), off + j * DIM, off + n * DIM + j * 8], axis=1))
        S = decode(np.concatenate(vecs)) @ Q.T
        loc = np.concatenate(locs)
        for qi in range(m):
            s = S[:, qi]
            idx = np.argpartition(-s, top)[:top] if len(s) > top else np.arange(len(s))
            cs, cl = np.concatenate([best[qi][0], s[idx]]), np.concatenate([best[qi][1], loc[idx]])
            if len(cs) > top:
                keep = np.argpartition(-cs, top)[:top]
                cs, cl = cs[keep], cl[keep]
            best[qi] = (cs, cl)
    out = []
    for s, loc in best:
        ids = np.empty(len(s), np.uint64)
        for r in np.unique(loc[:, 0]).tolist():
            sel = loc[:, 0] == r
            ids[sel] = _file(r)[0][loc[sel, 2][:, None] + np.arange(8)].view("<u8").ravel()
        out.append((s.astype(np.float32), ids, loc[:, 0].astype(np.int16), loc[:, 1]))
    return out


# ---- in the service process ----


def merge(results: list[tuple[np.ndarray, ...]], top: int) -> tuple[np.ndarray, ...]:
    """Per-process results of one query -> the best `top`, best first, ties broken by cell id."""
    if not results:
        return np.empty(0, np.float32), np.empty(0, np.uint64), np.empty(0, np.int16), np.empty(0, np.int64)
    cols = [np.concatenate([r[i] for r in results]) for i in range(4)]
    order = np.lexsort((cols[1], -cols[0]))[:top]
    return tuple(c[order] for c in cols)


def run_scope(
    scanner: Scanner, p: Plan, scope: Scope, Q: np.ndarray, top: int
) -> tuple[list[tuple[np.ndarray, ...]], dict]:
    """Scanner.run for a v2 plan: the same process pool, the v2 worker."""
    t0 = time.perf_counter()
    Q = np.ascontiguousarray(np.atleast_2d(Q), dtype=np.float32)
    per_part = max(1024, min(scanner.chunk_rows, -(-p.cells // (scanner.processes * 4))))
    parts = split(scope_pieces(scanner.build, p, scope, per_part), scanner.processes)
    source = (str(scanner.build.path), scanner.build.regions)
    if scanner.pool is None:
        outs = [scan_scope(w, Q, top, scanner.chunk_rows, source) for w in parts]
    else:
        futs = [scanner.pool.submit(scan_scope, w, Q, top, scanner.chunk_rows, source) for w in parts]
        outs = [f.result() for f in futs]
    merged = [merge([o[qi] for o in outs], top) for qi in range(len(Q))]
    return merged, {"processes": len(parts), "scan_ms": round((time.perf_counter() - t0) * 1e3, 1)}


def read_vectors(build: Build, regions: np.ndarray, offsets: np.ndarray) -> np.ndarray:
    """int8 [n, 64] stored vectors at (region index, byte offset), as the scan returns them."""
    out = np.empty((len(offsets), DIM), np.int8)
    for r in np.unique(regions).tolist():
        sel = np.flatnonzero(regions == r)
        mm = np.memmap(build.path / f"{build.regions[r]}.bin", dtype=np.uint8, mode="r")
        out[sel] = mm[np.asarray(offsets)[sel][:, None] + np.arange(DIM)].view(np.int8)
    return out


class CellSink(Protocol):
    def put(self, layer: str, ids: np.ndarray, vecs: np.ndarray) -> None: ...


@dataclass
class ScanResult:
    sites: list[dict]  # SiteV2 dicts, best first; "cells" when asked for
    plan: Plan
    stats: dict
    best: tuple[np.ndarray, ...] = field(repr=False)  # the kept cells: scores, ids, region index, vector offset


def find_sites(
    build: Build,
    scanner: Scanner,
    scope: Scope,
    q: np.ndarray,
    *,
    cells: int,
    k_sites: int,
    top: int,
    merge_m: float = 120,
    exclude: list[tuple[float, float]] | None = None,
    exclude_m: float = 200.0,
    return_cells: bool = False,
    cell_vectors: bool = False,
    extra_clusters: Sequence[int] = (),
    score_offset: float = 0.0,
    cache: CellSink | None = None,
) -> ScanResult:
    """Scan `cells` of the scope best-first for direction q (unit vector: cosine; LR: its weights, with the bias as
    score_offset), merge the best `top` cells into at most k_sites places, each with its best <= 10 cells if asked.
    `cache` (e.g. a CellCache) receives the vectors of every returned cell."""
    p = plan_scope(build, q, scope, cells, extra_clusters)
    ((s, ids, reg, voff),), st = run_scope(scanner, p, scope, np.asarray(q, np.float32)[None, :], top)
    s = s + np.float32(score_offset)
    names = [build.regions[r] for r in reg.tolist()]
    want = MAX_BEST_CELLS if (return_cells or cell_vectors) else 0
    sites = make_sites(
        s,
        ids,
        names,
        k_sites=k_sites,
        merge_m=merge_m,
        exclude=exclude,
        exclude_m=exclude_m,
        layer=build.layer,
        best_cells=want,
    )
    if want:
        idx = np.array([i for x in sites for i in x["_best"]], np.int64)
        vec = read_vectors(build, reg[idx], voff[idx]) if len(idx) else np.empty((0, DIM), np.int8)
        if cache is not None and len(idx):
            cache.put(build.layer, ids[idx], vec)
        lon, lat, _ = cell_centres(ids[idx])
        dec = decode(vec) if cell_vectors and len(idx) else None
        pos = 0
        for x in sites:
            out = []
            for i in x.pop("_best"):
                cell = {"cell_id": int(ids[i]), "lon": round(float(lon[pos]), 6), "lat": round(float(lat[pos]), 6)}
                cell["score"] = round(float(s[i]), 6)
                if dec is not None:
                    cell["vector"] = [float(v) for v in dec[pos]]
                out.append(cell)
                pos += 1
            x["cells"] = out
    stats = {
        "cells_in_scope": p.total,
        "cells_scanned": p.cells,
        "clusters_probed": len(p.clusters),
        "mode": "exact" if p.exact else "clusters",
        "processes": st["processes"],
        "top_cells": len(s),
        "bytes_read": p.cells * DIM + len(ids) * 8,
    }
    return ScanResult(sites, p, stats, (s, ids, reg, voff))


def budget(rule: ScanRule | None, scope_cells: int, n: int, scan_fraction: float, min_cells: int) -> int:
    """Cells to scan: the v2 rule, or the MS2 rule when a v2 request names none (scan_fraction, min_cells)."""
    if rule is not None:
        return scan_cells(rule, scope_cells, n)
    return min(scope_cells, max(math.ceil(scan_fraction * scope_cells), min_cells))
