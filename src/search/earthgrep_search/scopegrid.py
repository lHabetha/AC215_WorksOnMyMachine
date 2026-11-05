"""A coarse spatial index per region, so a polygon mask reads only the cells near the polygon (P20 follow-up).

The cluster index stores cells cluster by cluster, which says nothing about where they are: without help, a mask has
to read every id of every region it touches (all of the US for "national parks"). Once per build and region this
module writes, under <dir>/<REGION>.*:

    .perm   uint32 [cells]: the region's row numbers sorted by grid block (BLOCK x BLOCK cells of one UTM zone's grid,
            2.56 km at 40 m), ascending within a block
    .npz    off int64 [blocks + 1] (block b's rows are perm[off[b]:off[b+1]]) and zones int64 [Z, 6]: the region's
            exact cell extent per zone (zone, south, row_min, row_max, col_min, col_max), which also answers which
            regions a polygon touches

A mask then rasterizes each polygon at block size (all_touched, a superset), reads the rows of those blocks, their
ids, and tests them exactly (scopes.inside). Reads scale with the polygon's area, not the regions'. Building one region
is three passes over its ids (extent, block counts, scatter) with memory for one chunk plus the block counts.
"""

import threading
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any

import numpy as np

from earthgrep.grid import E0
from earthgrep_search.index import ROW_BYTES, Build
from earthgrep_search.sites import unpack_ids

BLOCK = 64  # cells per block side
STARTED = time.time()  # temp files older than this process were left by an earlier one (clean_stale)


def clean_stale(out: Path) -> list[Path]:
    """Delete the temp files (.{REGION}.{thread}.perm / .npz) a build interrupted by a crash or restart left in a
    grid directory: up to 4 bytes per row each, never renamed into place. Only files older than this process, so a
    build running now is never touched. Returns what was deleted."""
    gone = []
    for f in [*Path(out).glob(".*.perm"), *Path(out).glob(".*.npz")] if Path(out).is_dir() else []:
        try:
            if f.stat().st_mtime < STARTED:
                f.unlink()
                gone.append(f)
        except FileNotFoundError:
            continue
    return gone


def region_ids(build: Build, r: int, chunk: int = 1 << 24) -> Iterator[np.ndarray]:
    """The region's cell ids in row order, in chunks of about `chunk` (ids are 8-byte aligned in .bin). A generator:
    one chunk (plus the next cluster's ids) is in memory at a time, not the region's (3.5-7.6 GB of ids for Texas or
    Quebec, which a mask on a remote layer used to hold per request)."""
    words = np.memmap(build.path / f"{build.regions[r]}.bin", dtype="<u8", mode="r")
    start, n = (build.offsets[r] + build.counts[r] * 64) // 8, build.counts[r]
    c0 = 0
    cum = np.cumsum(n)
    while c0 < len(n):
        c1 = max(c0 + 1, int(np.searchsorted(cum, (cum[c0 - 1] if c0 else 0) + chunk)))
        nn, ss = n[c0:c1], start[c0:c1]
        tot = int(nn.sum())
        if tot:
            idx = np.repeat(ss - np.concatenate([[0], np.cumsum(nn)[:-1]]), nn) + np.arange(tot)
            yield np.asarray(words[idx])
        c0 = c1


def ids_at(build: Build, r: int, rows: np.ndarray) -> np.ndarray:
    """Cell ids at the region's row numbers."""
    words = np.memmap(build.path / f"{build.regions[r]}.bin", dtype="<u8", mode="r")
    row0 = build.offsets[r] // ROW_BYTES
    c = np.searchsorted(row0, rows, side="right") - 1
    return np.asarray(words[(build.offsets[r, c] + build.counts[r, c] * 64) // 8 + (rows - row0[c])])


def extents(chunks: Iterable[np.ndarray]) -> np.ndarray:
    """int64 [Z, 6]: (zone, south, row_min, row_max, col_min, col_max) of the cells, per UTM zone."""
    ext: dict[int, list[int]] = {}
    for ids in chunks:
        u = unpack_ids(ids)
        key = u["zone"] * 2 + u["south"]
        for k in np.unique(key).tolist():
            s = key == k
            e = [int(u["row"][s].min()), int(u["row"][s].max()), int(u["col"][s].min()), int(u["col"][s].max())]
            o = ext.get(k, e)
            ext[k] = [min(o[0], e[0]), max(o[1], e[1]), min(o[2], e[2]), max(o[3], e[3])]
    return np.array([[k // 2, k % 2, *e] for k, e in sorted(ext.items())], np.int64).reshape(-1, 6)


class Layout:
    """Block numbering of one region: zone z's blocks are base[z] + (row // BLOCK - br0) * nbc + col // BLOCK - bc0."""

    def __init__(self, zones: np.ndarray) -> None:
        self.zones = zones
        self.keys = zones[:, 0] * 2 + zones[:, 1]
        self.br0, self.bc0 = zones[:, 2] // BLOCK, zones[:, 4] // BLOCK
        self.nbr, self.nbc = zones[:, 3] // BLOCK - self.br0 + 1, zones[:, 5] // BLOCK - self.bc0 + 1
        self.base = np.concatenate([[0], np.cumsum(self.nbr * self.nbc)])

    @property
    def blocks(self) -> int:
        return int(self.base[-1])

    def block_of(self, ids: np.ndarray) -> np.ndarray:
        u = unpack_ids(ids)
        z = np.searchsorted(self.keys, u["zone"] * 2 + u["south"])
        return self.base[z] + (u["row"] // BLOCK - self.br0[z]) * self.nbc[z] + (u["col"] // BLOCK - self.bc0[z])


def build_grid(build: Build, r: int, out: Path) -> None:
    """Write <out>/<REGION>.perm and .npz (see the module docstring); atomic per file pair."""
    write_grid(build.regions[r], lambda: region_ids(build, r), out)


def write_grid(name: str, chunks: Callable[[], Iterable[np.ndarray]], out: Path) -> None:
    """build_grid for any list of cell ids: chunks() yields them in row order (called three times); the change
    store's regions use it too (earthgrep_search.history.scope)."""
    lay = Layout(extents(chunks()))
    counts = np.zeros(lay.blocks, np.int64)
    for ids in chunks():
        counts += np.bincount(lay.block_of(ids), minlength=lay.blocks)
    off = np.concatenate([[0], np.cumsum(counts)])
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / f".{name}.{threading.get_ident()}"
    perm = np.memmap(f"{tmp}.perm", dtype="<u4", mode="w+", shape=(max(1, int(off[-1])),))
    cursor, start = off[:-1].copy(), 0
    for ids in chunks():
        key = lay.block_of(ids)
        order = np.argsort(key, kind="stable")
        sk = key[order]
        first = np.searchsorted(sk, sk)  # position of each key's first occurrence in sk
        perm[cursor[sk] + np.arange(len(sk)) - first] = (start + order).astype("<u4")
        cursor += np.bincount(key, minlength=lay.blocks)
        start += len(ids)
    perm.flush()
    del perm
    np.savez(f"{tmp}.npz", off=off, zones=lay.zones)
    Path(f"{tmp}.perm").replace(out / f"{name}.perm")
    Path(f"{tmp}.npz").replace(out / f"{name}.npz")


def load_grid(out: Path, region: str) -> tuple[Layout, np.ndarray, np.ndarray] | None:
    """(layout, off, perm) of a built region, or None."""
    if not (out / f"{region}.npz").is_file() or not (out / f"{region}.perm").is_file():
        return None
    z = np.load(out / f"{region}.npz")
    return Layout(z["zones"]), z["off"], np.memmap(out / f"{region}.perm", dtype="<u4", mode="r")


def candidate_rows(grid: tuple[Layout, np.ndarray, np.ndarray], geom: Any, level_m: int) -> np.ndarray:
    """Sorted row numbers of the region's cells in grid blocks the WGS84 polygon touches (a superset of the cells
    inside it)."""
    from affine import Affine
    from rasterio.features import rasterize

    from earthgrep_search.scopes import _zone_geom

    lay, off, perm = grid
    blocks = []
    size = BLOCK * level_m
    for i, (zone, south, *_rest) in enumerate(lay.zones.tolist()):
        g = _zone_geom(geom, zone, south)
        if g.is_empty:
            continue
        x0, y0, x1, y1 = g.bounds
        c0 = max(int(np.floor((x0 - E0) / size)), int(lay.bc0[i]))
        c1 = min(int(np.floor((x1 - E0) / size)), int(lay.bc0[i] + lay.nbc[i] - 1))
        r0 = max(int(np.floor(y0 / size)), int(lay.br0[i]))
        r1 = min(int(np.floor(y1 / size)), int(lay.br0[i] + lay.nbr[i] - 1))
        if c1 < c0 or r1 < r0:
            continue
        tf = Affine(size, 0, E0 + c0 * size, 0, -size, (r1 + 1) * size)  # north-up, block row r1 on top
        img = rasterize([g], out_shape=(r1 - r0 + 1, c1 - c0 + 1), transform=tf, all_touched=True, dtype="uint8")
        rr, cc = np.nonzero(img)
        blocks.append(lay.base[i] + (r1 - rr - lay.br0[i]) * lay.nbc[i] + (c0 + cc - lay.bc0[i]))
    if not blocks:
        return np.empty(0, np.int64)
    b = np.concatenate(blocks)
    lo, n = off[b], off[b + 1] - off[b]
    idx = np.repeat(lo - np.concatenate([[0], np.cumsum(n)[:-1]]), n) + np.arange(int(n.sum()))
    return np.sort(np.asarray(perm[idx]).astype(np.int64))
