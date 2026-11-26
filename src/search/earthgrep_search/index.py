"""The clustered, state-sharded l40 index as /v1/search reads it (format: docs/ms2/index-build.md, "File format").

    {REGION}.bin      for each cluster c = 0 .. k-1: int8 vectors [n_c, 64], then uint64 cell ids [n_c] (little-endian)
    {REGION}.offsets  uint64 [k, 2] = (byte offset of cluster c's block, n_c)
    centroids.f32     float32 [k, 64] unit rows, shared by all regions
    manifest.json     build id, k, regions, sha256 of every file

The writer and an equivalent reader live in earthgrep_index.clusters.shard (PR #12); this module only reads, with
memory-mapped files, in a pool of processes, which is what serving needs.

Search = plan + scan:
  plan  rank the k centroids by dot product with the query; take clusters in that order until the cells they hold in
        the chosen regions reach max(scan_fraction x cells in those regions, min_cells) (the rule of index-build.md,
        "Recommendation for serving"); a budget >= every cell is an exact scan.
  scan  read those clusters' vectors, decode them with earthgrep.aef.decode (de-quantise + L2-normalise, the one
        decoding of the MS2 vector space), score by dot product, keep the best `top` cells. The work is split into
        contiguous byte ranges over W processes; each returns its own top cells and the parent merges them.
"""

import json
import mmap
import os
import time
from collections.abc import Collection
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from multiprocessing import get_context
from pathlib import Path

import numpy as np

from earthgrep.aef import DIM, decode

ROW_BYTES = DIM + 8  # int8 vector + uint64 id per cell
NONE_REGION = "US-NONE"  # cells outside every state: stored, never served


@dataclass(frozen=True)
class Build:
    path: Path
    build_id: str
    layer: str
    level_m: int
    k: int
    regions: tuple[str, ...]  # regions with a shard on disk, in manifest order
    served: tuple[str, ...]  # regions a query may name; "US" = all of them
    centroids: np.ndarray = field(repr=False)  # float32 [k, 64]
    offsets: np.ndarray = field(repr=False)  # int64 [R, k] byte offset of each cluster's block
    counts: np.ndarray = field(repr=False)  # int64 [R, k] cells per cluster
    # hot/cold tiers (docs/hot-cold-tiers.md): each region's .bin, in self.regions order (the layer's directory, or a
    # sparse copy in the S3 mirror), and the regions read from S3 (cold: a mirror fetches what a scan reads first)
    files: tuple[str, ...] = ()
    cold: frozenset[str] = frozenset()

    def bin(self, r: int) -> Path:
        """Region r's .bin (a cold region's is a sparse mirror file: fetch what you read first)."""
        return Path(self.files[r]) if self.files else self.path / f"{self.regions[r]}.bin"

    def cold_index(self) -> list[int]:
        return [i for i, r in enumerate(self.regions) if r in self.cold]

    def region_index(self, names: list[str]) -> list[int]:
        """Region names -> sorted indices into self.regions. A name is a served region ("US-MA", "DE-BY"), a country
        code standing for all its regions ("US", "DE"), or "ALL" (every served region). Raises KeyError otherwise."""
        out: set[int] = set()
        for name in names:
            if name in self.served:
                out.add(self.regions.index(name))
                continue
            match = self.served if name == "ALL" else [r for r in self.served if r.startswith(f"{name}-")]
            if not match:
                raise KeyError(name)
            out.update(self.regions.index(r) for r in match)
        return sorted(out)

    @property
    def cells(self) -> int:
        return int(self.counts.sum())


def resolve_build_dir(index_root: Path, layer: str, pin: str | None = None) -> Path:
    """index_root/layer/<pin> if pinned, else index_root/layer/current, else the newest build directory (by name,
    which ends in a UTC timestamp). Raises FileNotFoundError if there is none (e.g. the index is still copying)."""
    base = Path(index_root) / layer
    if pin:
        path = base / pin
    elif (base / "current").exists():
        path = (base / "current").resolve()
    else:
        builds = sorted(p for p in base.glob("*") if (p / "manifest.json").is_file()) if base.is_dir() else []
        if not builds:
            raise FileNotFoundError(f"no index build under {base}")
        path = builds[-1]
    if not (path / "manifest.json").is_file():
        raise FileNotFoundError(f"no manifest.json in {path}")
    return path


def load_build(
    path: Path,
    layer: str,
    cold_dir: Path | None = None,
    force_cold: Collection[str] = (),
    remote: bool = False,
) -> Build:
    """Manifest, centroids and every region's offsets (1 MiB each at k = 65,536); the .bin files are only opened by
    the scan processes. Checks that each region's offsets tile its .bin exactly (cheap, catches a partial copy).

    Hot/cold tiers: a region whose .bin is not in `path` (or that is in `force_cold`) is taken from `cold_dir` (its
    sparse copy in the S3 mirror, remote.Mirror with `only`) and marked cold; without a copy there it is left out.
    `remote`: the whole build is a mirror (every region cold)."""
    path = Path(path)
    manifest = json.loads((path / "manifest.json").read_text())
    k = int(manifest["k"])
    centroids = np.fromfile(path / "centroids.f32", dtype="<f4").reshape(-1, DIM)
    if len(centroids) != k:
        raise ValueError(f"centroids.f32 has {len(centroids)} rows, manifest k = {k}")
    force = set(force_cold)
    where: dict[str, Path] = {}
    cold: set[str] = set()
    for r in manifest["regions"]:
        if r not in force and (path / f"{r}.bin").is_file():
            where[r] = path
            if remote:
                cold.add(r)
        elif cold_dir is not None and (Path(cold_dir) / f"{r}.bin").is_file():
            where[r] = Path(cold_dir)
            cold.add(r)
    regions = list(where)
    if not regions:
        raise FileNotFoundError(f"no region shards in {path}")
    offsets = np.empty((len(regions), k), np.int64)
    counts = np.empty((len(regions), k), np.int64)
    for i, r in enumerate(regions):
        d = where[r]
        off = np.fromfile(d / f"{r}.offsets", dtype="<u8").reshape(-1, 2).astype(np.int64)
        if len(off) != k:
            raise ValueError(f"{r}.offsets lists {len(off)} clusters, expected {k}")
        ends = off[:, 0] + off[:, 1] * ROW_BYTES
        size = (d / f"{r}.bin").stat().st_size
        if off[0, 0] != 0 or (off[1:, 0] != ends[:-1]).any() or ends[-1] != size:
            raise ValueError(f"{r}: offsets do not tile {r}.bin ({size} bytes)")
        offsets[i], counts[i] = off[:, 0], off[:, 1]
    served = manifest.get("served_regions") or [r for r in regions if r != NONE_REGION]
    return Build(
        path=path,
        build_id=manifest["build_id"],
        layer=layer,
        level_m=int(manifest.get("level_m", 40)),
        k=k,
        regions=tuple(regions),
        served=tuple(r for r in served if r in regions and r != NONE_REGION),
        centroids=np.ascontiguousarray(centroids, dtype=np.float32),
        offsets=offsets,
        counts=counts,
        files=tuple(str(where[r] / f"{r}.bin") for r in regions),
        cold=frozenset(cold),
    )


@dataclass(frozen=True)
class Plan:
    regions: list[int]
    clusters: np.ndarray  # cluster ids in probe order
    cells: int  # cells the scan will score
    budget: int  # max(scan_fraction x total, min_cells)
    total: int  # cells in the chosen regions

    @property
    def exact(self) -> bool:
        return self.cells >= self.total


def plan(build: Build, q: np.ndarray, regions: list[int], scan_fraction: float, min_cells: int) -> Plan:
    """Clusters nearest to q (dot product with the centroids) until the chosen regions' cells in them reach the
    budget. The cluster order is global (one centroid set for all states), so it is the same in every region."""
    per_cluster = build.counts[regions].sum(axis=0)
    total = int(per_cluster.sum())
    budget = max(int(np.ceil(scan_fraction * total)), int(min_cells))
    if budget >= total:
        clusters = np.flatnonzero(per_cluster)
        return Plan(regions, clusters, total, budget, total)
    order = np.argsort(-(build.centroids @ q), kind="stable")
    cum = np.cumsum(per_cluster[order])
    n = int(np.searchsorted(cum, budget)) + 1  # first prefix whose cells reach the budget
    clusters = order[:n]
    return Plan(regions, clusters, int(cum[n - 1]), budget, total)


def pieces(build: Build, p: Plan, max_rows: int) -> np.ndarray:
    """The plan as int64 rows (region, block offset, n_c, first row, end row), sorted by (region, offset) so every
    process reads its files front to back. Clusters larger than max_rows are split into several rows."""
    rows = []
    for r in p.regions:
        cl = np.sort(p.clusters)
        n = build.counts[r, cl]
        keep = n > 0
        cl, n = cl[keep], n[keep]
        off = build.offsets[r, cl]
        for o, cnt in zip(off.tolist(), n.tolist(), strict=True):
            for j0 in range(0, cnt, max_rows):
                rows.append((r, o, cnt, j0, min(cnt, j0 + max_rows)))
    return np.array(rows, dtype=np.int64).reshape(-1, 5)


def split(work: np.ndarray, parts: int) -> list[np.ndarray]:
    """Contiguous runs of `work` rows with about equal cells each (at most `parts`, none empty)."""
    if not len(work):
        return []
    cells = np.cumsum(work[:, 4] - work[:, 3])
    cuts = np.searchsorted(cells, cells[-1] * np.arange(1, parts) / parts, side="right")
    return [w for w in np.split(work, np.unique(cuts)) if len(w)]


# ---- scan (runs in the worker processes; also callable in-process) ----

_PATH: Path | None = None
_BINS: tuple[str, ...] = ()  # each region's .bin (Build.files)
_FILES: dict[str, tuple[np.memmap, mmap.mmap | None]] = {}  # .bin path -> open .bin


# BLAS threads per scan process. numpy's wheels use OpenBLAS, which starts one thread per CPU in every process at
# import time: 8 processes x 8 threads on eg-core made the matrix products 5-10x slower. The variables must be in the
# environment before a worker imports numpy, so Scanner sets them in the parent before the pool spawns.
BLAS_ENV = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")


def init_worker(path: str, files: tuple[str, ...]) -> None:
    """Select the build the next scans read (its directory and each region's .bin, Build.files). Files stay open, so
    one pool can serve several layers."""
    global _PATH, _BINS
    _PATH, _BINS = Path(path), tuple(files)


def _file(r: int) -> tuple[np.memmap, mmap.mmap | None]:
    if _PATH is None:
        raise RuntimeError("init_worker was not called")
    key = _BINS[r]
    if key not in _FILES:
        mm = np.memmap(key, dtype=np.uint8, mode="r")
        _FILES[key] = (mm, getattr(mm, "_mmap", None))
    return _FILES[key]


def _prefetch(rows: np.ndarray) -> None:
    """Ask the kernel to start reading these blocks now (asynchronous), so the disk works on many requests at once
    while this process decodes and scores the previous chunk."""
    if not hasattr(mmap, "MADV_WILLNEED"):
        return
    page = mmap.PAGESIZE
    for r, off, _n, j0, j1 in rows.tolist():
        _, raw = _file(r)
        if raw is None:
            continue
        a = off + j0 * DIM
        start = a - a % page
        try:
            raw.madvise(mmap.MADV_WILLNEED, start, off + j1 * DIM - start)
        except OSError, ValueError:
            return


def _chunks(work: np.ndarray, rows: int) -> list[np.ndarray]:
    sizes = np.cumsum(work[:, 4] - work[:, 3])
    cuts = np.searchsorted(sizes, np.arange(rows, int(sizes[-1]), rows), side="right") if len(work) else []
    return [c for c in np.split(work, np.unique(cuts)) if len(c)]


def scan(
    work: np.ndarray,
    Q: np.ndarray,
    top: int,
    chunk_rows: int,
    source: tuple[str, tuple[str, ...]] | None = None,
    floor: float | None = None,
) -> list[tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """Score every cell of the work rows against each query row of Q [m, 64] (float32 unit vectors). `source` =
    (build path, regions) selects the build first (a pool shared by several layers); None = the last one selected.
    `floor` drops cells scoring below it (change search keeps every cell above a line, not a fixed number).
    Returns per query (scores float32 [t], cell ids uint64 [t], region index int16 [t]), best first, t <= top."""
    if source is not None:
        init_worker(*source)
    m = len(Q)
    best_s = [np.empty(0, np.float32) for _ in range(m)]
    best_loc = [np.empty((0, 2), np.int64) for _ in range(m)]  # (region, byte offset of the cell id)
    chunks = _chunks(work, chunk_rows)
    if chunks:
        _prefetch(chunks[0])
    for i, ch in enumerate(chunks):
        if i + 1 < len(chunks):
            _prefetch(chunks[i + 1])
        parts = [_file(r)[0][off + j0 * DIM : off + j1 * DIM] for r, off, _n, j0, j1 in ch.tolist()]
        vec = np.concatenate(parts).view(np.int8).reshape(-1, DIM)
        S = decode(vec) @ Q.T
        n_rows = ch[:, 4] - ch[:, 3]
        starts = np.concatenate([[0], np.cumsum(n_rows)[:-1]])
        for qi in range(m):
            s = S[:, qi]
            idx = np.argpartition(-s, top)[:top] if len(s) > top else np.arange(len(s))
            if floor is not None:
                idx = idx[s[idx] >= floor]
            p = np.searchsorted(starts, idx, side="right") - 1
            j = ch[p, 3] + idx - starts[p]
            id_off = ch[p, 1] + ch[p, 2] * DIM + j * 8
            cand_s = np.concatenate([best_s[qi], s[idx]])
            cand_loc = np.concatenate([best_loc[qi], np.stack([ch[p, 0], id_off], axis=1)])
            if len(cand_s) > top:
                keep = np.argpartition(-cand_s, top)[:top]
                cand_s, cand_loc = cand_s[keep], cand_loc[keep]
            best_s[qi], best_loc[qi] = cand_s, cand_loc
    out = []
    for qi in range(m):
        order = np.argsort(-best_s[qi], kind="stable")
        s, loc = best_s[qi][order], best_loc[qi][order]
        ids = np.empty(len(s), np.uint64)
        for r in np.unique(loc[:, 0]).tolist():
            sel = loc[:, 0] == r
            raw = _file(r)[0]
            ids[sel] = raw[loc[sel, 1][:, None] + np.arange(8)].view("<u8").ravel()
        out.append((s.astype(np.float32), ids, loc[:, 0].astype(np.int16)))
    return out


def merge_top(results: list[tuple[np.ndarray, np.ndarray, np.ndarray]], top: int) -> tuple[np.ndarray, ...]:
    """Merge per-process (scores, ids, regions) of one query into the overall best `top`, best first."""
    if not results:
        return np.empty(0, np.float32), np.empty(0, np.uint64), np.empty(0, np.int16)
    s = np.concatenate([r[0] for r in results])
    ids = np.concatenate([r[1] for r in results])
    reg = np.concatenate([r[2] for r in results])
    if len(s) > top:  # cut to the best `top` (plus ties at the boundary) before the full sort
        cut = np.partition(-s, top - 1)[top - 1]
        keep = -s <= cut
        s, ids, reg = s[keep], ids[keep], reg[keep]
    order = np.lexsort((ids, -s))[:top]  # ties broken by cell id, so the result does not depend on the split
    return s[order], ids[order], reg[order]


class Scanner:
    """A pool of scan processes over one build (processes <= 1: scan in the calling process). Pass `pool` (another
    Scanner's) to scan several builds with one set of processes; only the scanner that made the pool closes it."""

    def __init__(
        self, build: Build, processes: int, chunk_rows: int = 1 << 18, pool: ProcessPoolExecutor | None = None
    ) -> None:
        self.build = build
        self.processes = max(1, processes)
        self.chunk_rows = chunk_rows
        self.pool: ProcessPoolExecutor | None = pool
        self.owns_pool = pool is None
        self.source = (str(build.path), tuple(str(build.bin(r)) for r in range(len(build.regions))))
        if pool is None and self.processes > 1:
            for var in BLAS_ENV:  # inherited by the spawned workers (the parent's BLAS is already initialised)
                os.environ.setdefault(var, "1")
            self.pool = ProcessPoolExecutor(
                self.processes, mp_context=get_context("spawn"), initializer=init_worker, initargs=self.source
            )

    def run(
        self, p: Plan, Q: np.ndarray, top: int, floor: float | None = None
    ) -> tuple[list[tuple[np.ndarray, ...]], dict]:
        """Scan a plan for each query row of Q (cells below `floor` dropped). Returns per query (scores, ids,
        regions) and timing stats."""
        t0 = time.perf_counter()
        Q = np.ascontiguousarray(np.atleast_2d(Q), dtype=np.float32)
        per_part = max(1024, min(self.chunk_rows, -(-p.cells // (self.processes * 4))))
        work = pieces(self.build, p, per_part)
        parts = split(work, self.processes)
        if self.pool is None:
            outs = [scan(w, Q, top, self.chunk_rows, self.source, floor) for w in parts]
        else:
            futs = [self.pool.submit(scan, w, Q, top, self.chunk_rows, self.source, floor) for w in parts]
            outs = [f.result() for f in futs]
        merged = [merge_top([o[qi] for o in outs], top) for qi in range(len(Q))]
        stats = {"processes": len(parts), "scan_ms": round((time.perf_counter() - t0) * 1e3, 1)}
        return merged, stats

    def warm_up(self) -> None:
        """Start every process (spawn + imports take ~1 s each) before the first query."""
        if self.pool is not None:
            list(self.pool.map(_noop, range(self.processes)))

    def close(self) -> None:
        if self.pool is not None and self.owns_pool:
            self.pool.shutdown(cancel_futures=True)


def _noop(_: int) -> int:
    return os.getpid()
