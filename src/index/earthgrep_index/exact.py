"""Exact (brute-force) inner-product search over a memory-mapped layer: the reference every ANN is measured against,
and the right backend whenever the layer (or the region) is small enough to scan."""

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

    def _scan_tile(self, tile_no: int, q: np.ndarray, k: int) -> Hits:
        v = self.layer.vectors(tile_no)
        best = Hits(np.empty(0, np.int64), np.empty(0, np.float32))
        for start in range(0, len(v), CHUNK):
            block = v[start : start + CHUNK]
            f = block.astype(np.float32)
            f *= np.abs(f)  # dequantise up to the constant 1/127.5**2, applied to q instead
            s = f @ q
            s[block[:, 0] == MASKED] = -np.inf
            offsets = np.arange(start, start + len(block))
            cand = top_k(internal_ids(tile_no, offsets), s, k)
            best = top_k(np.concatenate([best.ids, cand.ids]), np.concatenate([best.scores, cand.scores]), k)
        return best

    def search(self, q: np.ndarray, k: int) -> Hits:
        qs = (np.asarray(q, np.float32) / 127.5**2).astype(np.float32)
        with ThreadPoolExecutor(self.workers) as pool:
            parts = list(pool.map(lambda t: self._scan_tile(t, qs, k), range(len(self.layer.tiles))))
        hits = top_k(np.concatenate([p.ids for p in parts]), np.concatenate([p.scores for p in parts]), k)
        keep = np.isfinite(hits.scores)
        return Hits(hits.ids[keep], hits.scores[keep])
