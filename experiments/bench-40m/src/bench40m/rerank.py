"""Exact re-rank of first-pass candidates from the int8 layer on the local SSD (PLAN Task 12).

Candidates are read with os.pread at their byte offsets in the tile .npy files, sorted by (tile, offset) so reads
walk each file forwards, with all candidates of one 4 KiB page served by a single read; several threads keep the
NVMe queue full. cold=True keeps the page cache out of the measurement (posix_fadvise DONTNEED on Linux, F_NOCACHE
reads on macOS), as for a server whose cache holds other data. Scores use the exact reference's expression,
(v * |v|) . (q / 127.5**2), so a re-ranked cell scores bit-identically to bench40m.exact.
"""

import fcntl
import functools
import os
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from earthgrep.aef import DIM
from earthgrep.layers import tile_paths
from earthgrep_index.layerview import SCALE, LayerView

PAGE = 4096


@functools.cache
def _data_offset(path: str) -> int:
    """Byte offset of the array data in a .npy file (after its header; np.save writes format 1.0 or 2.0)."""
    with open(path, "rb") as f:
        version = np.lib.format.read_magic(f)
        readers = {(1, 0): np.lib.format.read_array_header_1_0, (2, 0): np.lib.format.read_array_header_2_0}
        readers[version](f)
        return f.tell()


def read_cells(layer: LayerView, tile_no: np.ndarray, offset: np.ndarray, threads: int, cold: bool) -> tuple:
    """int8 (n, 64) rows of the given cells, in the given order, plus an info dict (timings, I/O counts)."""
    t0 = time.time()
    tile_no, offset = np.asarray(tile_no), np.asarray(offset)
    order = np.lexsort((offset, tile_no))
    st, so = tile_no[order], offset[order]
    vec = np.empty((len(order), DIM), np.int8)
    groups = np.flatnonzero(np.diff(st, prepend=-1)) if len(order) else np.empty(0, int)
    bounds = list(zip(groups, [*groups[1:], len(order)], strict=True))
    paths = [
        str(tile_paths(layer.layer_dir, layer.tiles[int(st[a])].zone, layer.tiles[int(st[a])].tile_id)[0])
        for a, _ in bounds
    ]
    if cold and hasattr(os, "posix_fadvise"):  # Linux (the VM): evict the files' pages before reading
        for path in paths:
            fd = os.open(path, os.O_RDONLY)
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            os.close(fd)
    t1 = time.time()

    def read_tile(i: int) -> int:
        a, b = bounds[i]
        fd = os.open(paths[i], os.O_RDONLY)
        if cold and not hasattr(os, "posix_fadvise"):  # macOS: no fadvise; F_NOCACHE makes this fd bypass the cache
            fcntl.fcntl(fd, fcntl.F_NOCACHE, 1)
        elif cold:  # random access: no readahead beyond the pages actually asked for
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_RANDOM)
        try:
            start = _data_offset(paths[i]) + so[a:b].astype(np.int64) * DIM
            page = start // PAGE
            firsts = np.flatnonzero(np.diff(page, prepend=-1))
            for s0, e0 in zip(firsts, [*firsts[1:], b - a], strict=True):
                lo, hi = int(start[s0]), int(start[e0 - 1]) + DIM
                buf = np.frombuffer(os.pread(fd, hi - lo, lo), np.int8)
                vec[a + s0 : a + e0] = buf[(start[s0:e0] - lo)[:, None] + np.arange(DIM)]
            return len(firsts)
        finally:
            os.close(fd)

    with ThreadPoolExecutor(max(1, threads)) as pool:
        pages = sum(pool.map(read_tile, range(len(bounds))))
    out = np.empty_like(vec)
    out[order] = vec
    info = {
        "cells": len(order),
        "pages": int(pages),
        "tiles": len(bounds),
        "fadvise_s": round(t1 - t0, 4),
        "io_s": round(time.time() - t1, 4),
    }
    return out, info


def rerank(
    layer: LayerView, tile_no: np.ndarray, offset: np.ndarray, q: np.ndarray, k: int, threads: int, cold: bool
) -> tuple[np.ndarray, np.ndarray, dict]:
    """Exact top-k of the candidate cells: (internal ids, scores, info with timings and I/O counts)."""
    vec, info = read_cells(layer, tile_no, offset, threads, cold)
    t2 = time.time()
    f = vec.astype(np.float32)
    f *= np.abs(f)
    scores = f @ (np.asarray(q, np.float32) * SCALE).astype(np.float32)
    ids = (np.asarray(tile_no).astype(np.int64) << 32) | np.asarray(offset).astype(np.int64)
    best = np.lexsort((ids, -scores))[:k]
    score_s = time.time() - t2
    # total_s is the query's own work (reads + scoring); evicting the cache for a cold run (fadvise_s) is harness work
    info |= {"score_s": round(score_s, 4), "total_s": round(info["io_s"] + score_s, 4)}
    return ids[best], scores[best], info
