"""Real in-RAM first-pass layouts (PLAN Task 12): FAISS scalar-quantizer shards and packed sign bits, over the
VALID cells only, concatenated tile by tile in layer order. A result is a position ("rank") in that order; no
per-cell ids are stored (5.37 B x 8 B = 43 GB). rank_to_cell maps the C candidates back to (tile, offset) through
the tile masks: one bit per cell (0.8 GB) plus the number of valid cells before each row.
"""

from concurrent.futures import ThreadPoolExecutor

import faiss
import numba
import numpy as np

from bench40m.quant import pack_signs, sign_luts
from earthgrep.aef import MASKED
from earthgrep_index.layerview import LayerView, dequantise_rows

QT = {4: faiss.ScalarQuantizer.QT_4bit, 6: faiss.ScalarQuantizer.QT_6bit, 8: faiss.ScalarQuantizer.QT_8bit}
CHUNK = 1 << 20
HIST_BINS = 1 << 16


def valid_index(layer: LayerView) -> dict:
    """tile_start (T+1,) int64: rank of each tile's first valid cell; row_start (T, H+1) int32: valid cells before
    each row of a tile; masks (T, H, W/8) uint8: packed valid bits (bit order little, as np.packbits)."""
    h, w = layer.tiles[0].height, layer.tiles[0].width
    if any((t.height, t.width) != (h, w) for t in layer.tiles):
        raise ValueError("tiles of different sizes in one layer")
    masks = np.empty((len(layer.tiles), h, (w + 7) // 8), np.uint8)
    row_start = np.zeros((len(layer.tiles), h + 1), np.int32)
    for t in range(len(layer.tiles)):
        valid = (np.asarray(layer.vectors(t)[:, 0]) != MASKED).reshape(h, w)
        masks[t] = np.packbits(valid, axis=1, bitorder="little")
        row_start[t, 1:] = np.cumsum(valid.sum(axis=1))
    tile_start = np.concatenate([[0], np.cumsum(row_start[:, -1].astype(np.int64))])
    return {"tile_start": tile_start, "row_start": row_start, "masks": masks, "width": w}


@numba.njit(cache=True)
def _cols(masks: np.ndarray, tiles: np.ndarray, rows: np.ndarray, j: np.ndarray) -> np.ndarray:
    """Column of the j-th set bit in mask row (tile, row), for every candidate."""
    out = np.empty(len(tiles), np.int64)
    for i in range(len(tiles)):
        need = j[i]
        row = masks[tiles[i], rows[i]]
        for byte in range(row.shape[0]):
            v = row[byte]
            n = 0
            x = v
            while x:
                x &= x - 1
                n += 1
            if need < n:
                for bit in range(8):
                    if (v >> bit) & 1:
                        if need == 0:
                            out[i] = byte * 8 + bit
                            break
                        need -= 1
                break
            need -= n
    return out


def rank_to_cell(vi: dict, ranks: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Valid-cell ranks -> (tile number, row-major offset in the tile)."""
    ranks = np.asarray(ranks, np.int64)
    tiles = np.searchsorted(vi["tile_start"], ranks, side="right") - 1
    local = ranks - vi["tile_start"][tiles]
    rows = np.empty(len(ranks), np.int64)
    for t in np.unique(tiles):
        sel = tiles == t
        rows[sel] = np.searchsorted(vi["row_start"][t], local[sel], side="right") - 1
    j = local - vi["row_start"][tiles, rows]
    cols = _cols(vi["masks"], tiles, rows, j)
    return tiles, rows * vi["width"] + cols


def _tile_groups(n_tiles: int, shards: int) -> list[np.ndarray]:
    return np.array_split(np.arange(n_tiles), min(n_tiles, shards))


def query_for(var: dict, basis: np.ndarray, q: np.ndarray) -> np.ndarray:
    """The (1, k) float32 query a variant's index is searched with (PCA variants: the first k projections)."""
    q = np.asarray(q, np.float32).reshape(1, -1)
    return q if var["basis"] != "pca" else np.ascontiguousarray(q @ basis.astype(np.float32)[:, : var["k"]])


def build_sq(layer: LayerView, basis: np.ndarray, var: dict, ranges: dict, shards: int) -> faiss.IndexShards:
    """FAISS IndexScalarQuantizer (inner product) per contiguous tile range, ranges fixed to the simulation's
    (so codes equal bench40m.quant's), joined with successive ids: a search returns global valid-cell ranks."""
    k, prefix = var["k"], "pca" if var["basis"] == "pca" else "raw"
    lo, hi = ranges[f"{prefix}_lo"][:k], ranges[f"{prefix}_hi"][:k]
    proj = basis.astype(np.float32)[:, :k] if var["basis"] == "pca" else None

    def build(tiles: np.ndarray) -> faiss.IndexScalarQuantizer:
        sub = faiss.IndexScalarQuantizer(k, QT[var["bits"]], faiss.METRIC_INNER_PRODUCT)
        faiss.copy_array_to_vector(np.r_[lo, hi - lo].astype(np.float32), sub.sq.trained)
        sub.is_trained = True
        for t in tiles:
            vec = layer.vectors(int(t))
            for start in range(0, len(vec), CHUNK):
                block = np.asarray(vec[start : start + CHUNK])
                f = dequantise_rows(block[block[:, 0] != MASKED])
                sub.add(np.ascontiguousarray(f @ proj) if proj is not None else f)
        return sub

    with ThreadPoolExecutor(shards) as pool:
        subs = list(pool.map(build, _tile_groups(len(layer.tiles), shards)))
    index = faiss.IndexShards(k, True, True)  # threaded, successive_ids
    for sub in subs:
        index.add_shard(sub)
    return index


def search(index: faiss.Index, q: np.ndarray, c: int) -> tuple[np.ndarray, np.ndarray]:
    """Top-c (global valid ranks, approximate scores) for one query."""
    scores, ranks = index.search(np.ascontiguousarray(q, np.float32), c)
    keep = ranks[0] >= 0
    return ranks[0][keep], scores[0][keep]


def build_sign(layer: LayerView) -> np.ndarray:
    """(n_valid, 8) uint8 packed sign bits in rank order."""
    parts = []
    for t in range(len(layer.tiles)):
        vec = layer.vectors(t)
        for start in range(0, len(vec), CHUNK):
            block = np.asarray(vec[start : start + CHUNK])
            parts.append(pack_signs(block[block[:, 0] != MASKED]))  # sign of v equals sign of v * |v|
    return np.concatenate(parts)


@numba.njit(parallel=True, cache=True)
def _sign_hist(codes: np.ndarray, lut: np.ndarray, lo: float, width: float, nbins: int, nthreads: int) -> np.ndarray:
    hist = np.zeros((nthreads, nbins), np.int64)
    n = codes.shape[0]
    step = (n + nthreads - 1) // nthreads
    for th in numba.prange(nthreads):
        for r in range(th * step, min(n, (th + 1) * step)):
            s = np.float32(0.0)
            for i in range(8):
                s += lut[i, codes[r, i]]
            b = int((s - lo) / width)
            hist[th, min(max(b, 0), nbins - 1)] += 1
    return hist.sum(axis=0)


@numba.njit(parallel=True, cache=True)
def _sign_collect(codes: np.ndarray, lut: np.ndarray, thr: float, nthreads: int, cap: int) -> tuple:
    n = codes.shape[0]
    step = (n + nthreads - 1) // nthreads
    ranks = np.empty((nthreads, cap), np.int64)
    scores = np.empty((nthreads, cap), np.float32)
    counts = np.zeros(nthreads, np.int64)
    for th in numba.prange(nthreads):
        for r in range(th * step, min(n, (th + 1) * step)):
            s = np.float32(0.0)
            for i in range(8):
                s += lut[i, codes[r, i]]
            if s >= thr:
                c = counts[th]
                ranks[th, c] = r
                scores[th, c] = s
                counts[th] = c + 1
    return ranks, scores, counts


def sign_search(codes: np.ndarray, q: np.ndarray, c: int) -> tuple[np.ndarray, np.ndarray]:
    """Top-c ranks by q . sign(x): a score histogram finds the c-th score's bin, a second pass collects every cell at
    or above that bin's lower edge (c plus the bin's occupancy), and an exact partition picks the c best."""
    lut = sign_luts(q)
    bound = float(np.abs(q).sum()) + 1e-3
    width = 2 * bound / HIST_BINS
    nthreads = numba.get_num_threads()
    hist = _sign_hist(codes, lut, -bound, width, HIST_BINS, nthreads)
    above = np.cumsum(hist[::-1])
    b = HIST_BINS - 1 - int(np.searchsorted(above, min(c, len(codes))))
    thr = -bound + b * width
    cap = int(above[HIST_BINS - 1 - b]) + 1
    ranks, scores, counts = _sign_collect(codes, lut, thr, nthreads, cap)
    r = np.concatenate([ranks[t, : counts[t]] for t in range(nthreads)])
    s = np.concatenate([scores[t, : counts[t]] for t in range(nthreads)])
    best = np.lexsort((r, -s))[:c]
    return r[best], s[best]
