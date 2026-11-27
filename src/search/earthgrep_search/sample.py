"""Cells with ids for LR (search agent v2): random background cells of a scope (/v1/sample, P18) and the cells of
example outlines (/v1/vectors return_cells, P17).

sample_cells   n distinct cells drawn uniformly from the scope's cells with a seeded generator, so the same seed and
               scope give the same cells every round; cells within exclude_m of an `exclude` point (the yes places)
               are dropped afterwards, so the rest of the set stays the same as yes places are added.
example_cells  a point gives the cell under it; an outline gives its cells (earthgrep_search.vectors.sample_polygon,
               at most max_cells_per_polygon) and keeps the `per_item` closest to their own mean, so stray cells at the
               edge (a road, a neighbour's roof) drop out.
"""

import json
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from scipy.spatial import KDTree

from earthgrep.aef import DIM, decode
from earthgrep.grid import E0, Cell, pack
from earthgrep_search.index import ROW_BYTES, Build
from earthgrep_search.remote import PAGE
from earthgrep_search.scanv2 import Scope, mask_rows
from earthgrep_search.sites import cell_albers, cell_centres, to_albers
from earthgrep_search.vectors import MASKED, VectorReader, locate_cells, sample_polygon

READ_THREADS = 32  # random 64-byte reads in flight: a 20,000-cell sample of a large scope is ~40,000 page faults
READ_CHUNK = 256  # cells per read task
_POOL = ThreadPoolExecutor(READ_THREADS, thread_name_prefix="sample-read")


def gather(mm: np.ndarray, starts: np.ndarray, length: int) -> np.ndarray:
    """uint8 [n, length]: mm[start : start + length] for each start, read by READ_THREADS threads (numpy's gather
    releases the GIL, so the page faults of a cold index run in parallel instead of one after the other)."""
    out = np.empty((len(starts), length), np.uint8)
    span = np.arange(length)

    def part(i: int) -> None:
        out[i : i + READ_CHUNK] = mm[starts[i : i + READ_CHUNK, None] + span]

    list(_POOL.map(part, range(0, len(starts), READ_CHUNK)))
    return out


def pick(scope: Scope, n: int, seed: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(scope region position, cluster, row j in the cluster) of min(n, scope cells) distinct cells, seeded."""
    flat = scope.counts.ravel()
    cum = np.cumsum(flat)
    total = int(cum[-1]) if len(cum) else 0
    if not total:
        return np.empty(0, np.int64), np.empty(0, np.int64), np.empty(0, np.int64)
    rng = np.random.default_rng(seed)
    draw = np.sort(rng.choice(total, size=min(n, total), replace=False))
    cell = np.searchsorted(cum, draw, side="right")  # index into flat = (region position, cluster)
    j = draw - np.concatenate([[0], cum])[cell]
    return cell // scope.counts.shape[1], cell % scope.counts.shape[1], j


def sample_rows(build: Build, scope: Scope, n: int, seed: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(build region index [m], byte offset of each cell's vector, of its id) in the region's .bin, for the
    min(n, scope cells) seeded random cells of the scope (pick; a masked scope's j-th cell mapped to its row)."""
    pos, cl, j = pick(scope, n, seed)
    regions = np.asarray(scope.regions, np.int64)[pos]
    off, cnt = build.offsets[regions, cl], build.counts[regions, cl]
    if scope.mask_dir is not None:  # j-th in-scope cell of the cluster -> its row in the cluster
        for r in np.unique(regions).tolist():
            sel = regions == r
            rows = mask_rows(scope.mask_dir, build.regions[r])
            row0 = off[sel] // ROW_BYTES
            j[sel] = rows[np.searchsorted(rows, row0) + j[sel]].astype(np.int64) - row0
    return regions, off + j * DIM, off + cnt * DIM + j * 8


def sample_pages(build: Build, scope: Scope, n: int, seed: int) -> dict[int, np.ndarray]:
    """{build region index: sorted page numbers} a sample reads, for a layer read from S3 to fetch first
    (earthgrep_search.remote.Mirror.fetch_pages). Only the pages of the sampled rows: a background sample of a large
    scope touches most clusters, and fetching whole clusters read nearly the whole region (65 GB for Quebec)."""
    regions, vo, io = sample_rows(build, scope, n, seed)
    out = {}
    for r in np.unique(regions).tolist():
        sel = regions == r
        v, i = vo[sel], io[sel]
        out[r] = np.unique(np.concatenate([v // PAGE, (v + DIM - 1) // PAGE, i // PAGE, (i + 7) // PAGE]))
    return out


def read_sample(
    build: Build, scope: Scope, n: int, seed: int, exclude: list[tuple[float, float]], exclude_m: float
) -> tuple[np.ndarray, np.ndarray]:
    """(cell ids uint64 [m], int8 vectors [m, 64]) of min(n, scope cells) random cells of the scope minus those
    within exclude_m of an exclude point, read from the build's files (local, or a mirror already fetched)."""
    regions, vo, io = sample_rows(build, scope, n, seed)
    ids = np.empty(len(regions), np.uint64)
    vecs = np.empty((len(regions), DIM), np.int8)
    for r in np.unique(regions).tolist():
        sel = np.flatnonzero(regions == r)
        mm = np.memmap(build.bin(r), dtype=np.uint8, mode="r")
        vecs[sel] = gather(mm, vo[sel], DIM).view(np.int8)
        ids[sel] = gather(mm, io[sel], 8).view("<u8").ravel()
    if exclude and len(ids):
        near = KDTree(to_albers(*np.asarray(exclude, float).T)).query(cell_albers(ids), distance_upper_bound=exclude_m)
        keep = near[0] > exclude_m
        ids, vecs = ids[keep], vecs[keep]
    return ids, vecs


def cell_ids(lon: np.ndarray, lat: np.ndarray, level_m: int) -> np.ndarray:
    """Grid ids (earthgrep.grid, D6) of the level_m cells under the points, in the zone the index uses (D14)."""
    epsg, cx, cy = locate_cells(lon, lat, level_m)
    out = [
        pack(Cell(int(e) % 100, int(e) // 100 == 327, level_m, int(y // level_m), int((x - E0) // level_m)))
        for e, x, y in zip(epsg.tolist(), cx.tolist(), cy.tolist(), strict=True)
    ]
    return np.array(out, np.uint64)


def example_cells(
    reader: VectorReader, points: list[dict], polygons: list[dict], max_cells: int, per_item: int
) -> list[tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """Per item (points first, then polygons): (cell ids, int8 vectors, closeness to the item's mean), best first,
    at most per_item. Masked cells are left out; an item with none gives empty arrays."""
    from shapely.geometry import shape
    from shapely.validation import make_valid

    lons, lats = [], []
    for p in points:
        lons.append(np.array([p["lon"]]))
        lats.append(np.array([p["lat"]]))
    for p in polygons:
        g = shape(p["geometry"])
        g = g if g.is_valid else make_valid(g)
        lo, la = sample_polygon(g, max_cells, reader.level_m, json.dumps(p["geometry"], sort_keys=True))
        lons.append(np.asarray(lo))
        lats.append(np.asarray(la))
    if not lons:
        return []
    lon, lat = np.concatenate(lons), np.concatenate(lats)
    raw = reader.read_cells(lon, lat)
    ids = cell_ids(lon, lat, reader.level_m)
    out, start = [], 0
    for lo in lons:
        sl = slice(start, start + len(lo))
        start += len(lo)
        ok = raw[sl, 0] != MASKED
        i, v = ids[sl][ok], raw[sl][ok]
        if not len(i):
            out.append((i, v, np.empty(0, np.float32)))
            continue
        _, keep = np.unique(i, return_index=True)  # a small outline can sample one cell twice
        i, v = i[np.sort(keep)], v[np.sort(keep)]
        d = decode(v)
        m = d.mean(axis=0)
        close = d @ (m / np.linalg.norm(m))
        order = np.argsort(-close, kind="stable")[:per_item]
        out.append((i[order], v[order], close[order]))
    return out


def cell_dicts(ids: np.ndarray, vecs: np.ndarray, scores: np.ndarray | None, with_vectors: bool) -> list[dict]:
    """Cells in the contract's shape (earthgrep.search_v2.Cell)."""
    if not len(ids):
        return []
    lon, lat, _ = cell_centres(ids)
    dec = decode(vecs) if with_vectors else None
    cells = []
    for k, cid in enumerate(ids.tolist()):
        c: dict = {"cell_id": int(cid), "lon": round(float(lon[k]), 6), "lat": round(float(lat[k]), 6)}
        if scores is not None:
            c["score"] = round(float(scores[k]), 6)
        if dec is not None:
            c["vector"] = [float(x) for x in dec[k]]
        cells.append(c)
    return cells
