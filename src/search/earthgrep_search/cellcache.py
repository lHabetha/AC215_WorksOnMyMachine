"""Cell vectors by cell id on the search box (for LR training cells, P35): vectors never leave the box, LR sends ids.

The cluster index has no id -> position lookup (cells are stored cluster by cluster), so the service remembers the
vectors of every cell it hands out: the best cells of v2 searches, the example cells of /v1/vectors return_cells and
/v1/sample cells. A miss (e.g. after a restart) falls back to reading the source COG at the cell's centre, which
gives the same values (docs/ms2/search.md: /v1/vectors points are equal to the index).
"""

import threading
from typing import Any

import numpy as np

from earthgrep.aef import DIM

MASKED = -128


class CellCache:
    """(layer, cell id) -> stored int8 vector, the oldest entries dropped first (a ring of `size` slots)."""

    def __init__(self, size: int) -> None:
        self.size = max(1, size)
        self.vecs = np.zeros((self.size, DIM), np.int8)
        self.keys: list[tuple[str, int] | None] = [None] * self.size
        self.slot: dict[tuple[str, int], int] = {}
        self.next = 0
        self.lock = threading.Lock()

    def put(self, layer: str, ids: np.ndarray, vecs: np.ndarray) -> None:
        with self.lock:
            for cid, v in zip(np.asarray(ids).tolist(), np.asarray(vecs, np.int8), strict=True):
                key = (layer, int(cid))
                i = self.slot.get(key)
                if i is None:
                    i = self.next
                    self.next = (self.next + 1) % self.size
                    old = self.keys[i]
                    if old is not None:
                        self.slot.pop(old, None)
                    self.keys[i], self.slot[key] = key, i
                self.vecs[i] = v

    def get(self, layer: str, ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(int8 [n, 64], found bool [n]); rows not found are MASKED."""
        ids = np.asarray(ids)
        out = np.full((len(ids), DIM), MASKED, np.int8)
        found = np.zeros(len(ids), bool)
        with self.lock:
            for k, cid in enumerate(ids.tolist()):
                i = self.slot.get((layer, int(cid)))
                if i is not None:
                    out[k], found[k] = self.vecs[i], True
        return out, found

    def __len__(self) -> int:
        return len(self.slot)


def lookup_cells(state: Any, layer: str, ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Stored int8 vectors of cell ids: the cache first, then the COGs (state.reader(layer)) at the cell centres.
    Returns (int8 [n, 64], found bool [n]); a cell outside every tile or masked stays MASKED / not found."""
    from earthgrep_search.sites import cell_centres, unpack_ids

    ids = np.asarray(ids, np.uint64)
    vecs, found = state.cells.get(layer, ids)
    u = unpack_ids(ids)
    valid = (u["zone"] >= 1) & (u["zone"] <= 60) & np.isin(u["level_m"], [10, 20, 40, 80, 160, 320, 640])
    miss = np.flatnonzero(~found & valid)  # a malformed id is simply not found
    if len(miss):
        lon, lat, _ = cell_centres(ids[miss])
        got = state.reader(layer).read_cells(lon, lat)
        ok = got[:, 0] != MASKED
        vecs[miss[ok]], found[miss[ok]] = got[ok], True
        state.cells.put(layer, ids[miss[ok]], got[ok])
    return vecs, found
