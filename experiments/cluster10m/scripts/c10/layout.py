"""Step 3c: the subset in cluster order on the local SSD.

    python -m c10.layout --label k65536

DATA/work/layout-{label}/: vectors.npy (n, 64) int8 and ids.npy (n,) int64 (internal ids: tile << 32 | row-major
offset, tile = LayerView order of the subset), cluster c at rows offsets[c]:offsets[c+1] (offsets.npy), cells inside
a cluster in ascending id. Built without random writes to the SSD: the position of every cell comes from a counting
sort (per tile, saved), then each pass reads every tile once and fills a RAM buffer of BUFFER_BYTES that is written
out sequentially.
"""

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor

import numba
import numpy as np

from c10.assign import layer_and_subset
from c10.common import DATA, log, write_json

BUFFER_BYTES = 200e9
ROW = 64 + 8


@numba.njit(cache=True)
def _positions(a: np.ndarray, nxt: np.ndarray, out: np.ndarray) -> None:
    for i in range(a.shape[0]):
        c = a[i]
        out[i] = nxt[c]
        nxt[c] += 1


def positions(assignments: list[np.ndarray], k: int) -> tuple[np.ndarray, list[np.ndarray]]:
    """offsets (k+1,) and, per tile, the cluster-order position of each valid cell (ascending id inside a cluster)."""
    counts = np.zeros(k, np.int64)
    for a in assignments:
        counts += np.bincount(a, minlength=k)
    offsets = np.concatenate([[0], np.cumsum(counts)])
    nxt = offsets[:-1].copy()
    out = []
    for a in assignments:
        pos = np.empty(len(a), np.int64)
        _positions(a.astype(np.int64), nxt, pos)
        out.append(pos)
    return offsets, out


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--label", required=True)
    p.add_argument("--threads", type=int, default=8)
    args = p.parse_args()
    layer, _ = layer_and_subset()
    work = DATA / "work" / f"assign-{args.label}"
    k = json.loads((work / "assign.json").read_text())["k"]
    out = DATA / "work" / f"layout-{args.label}"
    out.mkdir(parents=True, exist_ok=True)
    nt = len(layer.tiles)
    t0 = time.time()
    a = [np.load(work / f"a-{t:04d}.npy") for t in range(nt)]
    offsets, pos = positions(a, k)
    del a
    np.save(out / "offsets.npy", offsets)
    n = int(offsets[-1])
    if n != layer.n_valid:
        raise ValueError(f"{n} assigned cells, the subset has {layer.n_valid}")
    sort_s = time.time() - t0
    vec = np.lib.format.open_memmap(out / "vectors.npy", mode="w+", dtype=np.int8, shape=(n, 64))
    ids = np.lib.format.open_memmap(out / "ids.npy", mode="w+", dtype=np.int64, shape=(n,))
    step = int(BUFFER_BYTES // ROW)
    passes = []
    for j0 in range(0, n, step):
        j1 = min(n, j0 + step)
        t1 = time.time()
        vbuf = np.empty((j1 - j0, 64), np.int8)
        ibuf = np.full(j1 - j0, -1, np.int64)

        def fill(t: int, j0: int = j0, j1: int = j1, vbuf: np.ndarray = vbuf, ibuf: np.ndarray = ibuf) -> int:
            sel = np.flatnonzero((pos[t] >= j0) & (pos[t] < j1))
            if not len(sel):
                return 0
            offs = np.load(DATA / "work" / "valid" / f"{t:04d}.npy")[sel].astype(np.int64)
            path = layer.layer_dir / layer.tiles[t].zone / f"{layer.tiles[t].tile_id}.npy"
            rows = np.load(path).reshape(-1, 64)  # one sequential read of the tile
            dst = pos[t][sel] - j0
            vbuf[dst] = rows[offs]
            ibuf[dst] = (np.int64(t) << 32) | offs
            return len(sel)

        with ThreadPoolExecutor(args.threads) as pool:
            filled = sum(pool.map(fill, range(nt)))
        if filled != j1 - j0 or (ibuf < 0).any():
            raise ValueError(f"pass {j0}:{j1}: filled {filled} of {j1 - j0}")
        t2 = time.time()
        vec[j0:j1] = vbuf
        ids[j0:j1] = ibuf
        vec.flush()
        ids.flush()
        passes.append({"cells": j1 - j0, "fill_s": round(t2 - t1, 1), "write_s": round(time.time() - t2, 1)})
        log("pass", j0=j0, j1=j1, of=n, **passes[-1])
        del vbuf, ibuf
    res = {"label": args.label, "k": k, "n": n, "sort_s": round(sort_s, 1), "passes": passes,
           "total_s": round(time.time() - t0, 1), "bytes": n * ROW}
    write_json(out / "layout.json", res)
    log("done", **{k2: v for k2, v in res.items() if k2 != "passes"})


if __name__ == "__main__":
    main()
