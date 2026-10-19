"""The valid cells of a layer, chunk by chunk in rank order, prepared ahead in threads.

Reading a chunk through the memory map, dropping masked cells and de-quantising it (plus whatever the caller does
next, e.g. normalising or encoding) is numpy work that releases the GIL. Done on the consuming thread it left most
of the 64 cores idle while FAISS or numba waited (cluster assignment: ~33 of 64 busy; IVF build: 1 core).
"""

from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from itertools import islice

import numpy as np

from earthgrep.aef import MASKED
from earthgrep_index.layerview import LayerView, dequantise_rows

CHUNK = 1 << 20


def prefetched(
    layer: LayerView,
    fn: Callable[[np.ndarray], np.ndarray],
    chunk: int = CHUNK,
    depth: int = 8,
    threads: int = 8,
) -> Iterator[np.ndarray]:
    """fn(de-quantised valid rows) for every chunk of every tile, in rank order, up to `depth` chunks ahead in
    `threads` threads. Chunks without valid cells are skipped."""
    specs = [(t, s) for t in range(len(layer.tiles)) for s in range(0, layer.tiles[t].n_cells, chunk)]

    def prep(spec: tuple[int, int]) -> np.ndarray | None:
        t, s = spec
        block = np.asarray(layer.vectors(t)[s : s + chunk])
        f = dequantise_rows(block[block[:, 0] != MASKED])
        return fn(f) if len(f) else None

    with ThreadPoolExecutor(threads) as pool:
        it = iter(specs)
        pending = deque(pool.submit(prep, spec) for spec in islice(it, depth))
        while pending:
            out = pending.popleft().result()
            nxt = next(it, None)
            if nxt is not None:
                pending.append(pool.submit(prep, nxt))
            if out is not None:
                yield out
