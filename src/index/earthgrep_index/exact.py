"""Exact (brute-force) inner-product search over a memory-mapped layer: the reference every ANN is measured against,
and the right backend whenever the layer (or the region) is small enough to scan."""

from collections.abc import Collection
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from earthgrep.aef import MASKED
from earthgrep_index.layerview import Hits, LayerView, internal_ids, top_k

CHUNK = 1 << 20  # rows per block: 64 MB int8 -> 256 MB float32 per worker


class ExactIndex:
    exact = True

    def __init__(self, layer: LayerView, workers: int = 8) -> None:
        self.layer = layer
        self.workers = workers

    def tile_scores(self, tile_no: int, q: np.ndarray) -> np.ndarray:
        """Exact score of every cell of one tile, row-major (H*W,) float32; masked cells are -inf."""
        qs = (np.asarray(q, np.float32) / 127.5**2).astype(np.float32)
        v = self.layer.vectors(tile_no)
        out = np.empty(len(v), np.float32)
        for start in range(0, len(v), CHUNK):
            block = v[start : start + CHUNK]
            f = block.astype(np.float32)
            f *= np.abs(f)  # dequantise up to the constant 1/127.5**2, applied to q instead
            s = f @ qs
            s[block[:, 0] == MASKED] = -np.inf
            out[start : start + len(block)] = s
        return out

    def _scan_tile(self, tile_no: int, q: np.ndarray, k: int) -> Hits:
        s = self.tile_scores(tile_no, q)
        return top_k(internal_ids(tile_no, np.arange(len(s))), s, k)

    def search(self, q: np.ndarray, k: int, tile_nos: Collection[int] | None = None) -> Hits:
        """tile_nos: scan only these tiles (a region)."""
        tiles = range(len(self.layer.tiles)) if tile_nos is None else sorted(set(tile_nos))
        with ThreadPoolExecutor(self.workers) as pool:
            parts = list(pool.map(lambda t: self._scan_tile(t, q, k), tiles))
        hits = top_k(np.concatenate([p.ids for p in parts]), np.concatenate([p.scores for p in parts]), k)
        keep = np.isfinite(hits.scores)
        return Hits(hits.ids[keep], hits.scores[keep])
