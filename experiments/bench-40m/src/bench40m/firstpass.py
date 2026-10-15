"""Real in-RAM first-pass layouts (PLAN Task 12): FAISS scalar-quantizer shards and packed sign bits, over the
VALID cells only, concatenated tile by tile in layer order. A result is a position ("rank") in that order; no
per-cell ids are stored (5.37 B x 8 B = 43 GB). rank_to_cell maps the C candidates back to (tile, offset) through
the tile masks: one bit per cell (0.8 GB) plus the number of valid cells before each row.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import faiss
import numba
import numpy as np

from bench40m.quant import pack_signs, sign_luts
from earthgrep.aef import MASKED
from earthgrep_index.layerview import LayerView, dequantise_rows

QT = {4: faiss.ScalarQuantizer.QT_4bit, 6: faiss.ScalarQuantizer.QT_6bit, 8: faiss.ScalarQuantizer.QT_8bit}
CHUNK = 1 << 20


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


def valid_index_cached(layer: LayerView, path: Path) -> dict:
    """valid_index, kept on disk: it reads channel 0 of every cell (~5 min on the full layer)."""
    if path.exists():
        z = np.load(path)
        vi = {k: z[k] for k in z.files}
        vi["width"] = int(vi["width"])
        if vi["tile_start"][-1] != layer.n_valid:
            raise ValueError(f"{path} belongs to another layer")
        return vi
    vi = valid_index(layer)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp.npz")  # per process: a crash or a concurrent build never leaves half
    np.savez(tmp, **vi)
    tmp.replace(path)
    return vi


def valid_index_path(data_dir: Path, level: int, subset: str | None = None) -> Path:
    return Path(data_dir) / "work" / (f"valid-index-l{level}" + (f"-{subset}" if subset else "") + ".npz")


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


def sign_search(codes: np.ndarray, q: np.ndarray, c: int) -> tuple[np.ndarray, np.ndarray]:
    """Top-c ranks by q . sign(x): the clustered scanner's byte-LUT top-c (bench40m.ivf.scan_top: histogram, count,
    collect, exact partition) over all rows."""
    from bench40m.ivf import scan_top

    return scan_top(codes, np.array([0]), np.array([len(codes)]), sign_luts(q), c)
