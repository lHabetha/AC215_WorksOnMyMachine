"""Phase E baseline: exact top-K by brute force over every valid cell held in RAM as int8, no compression.

    python -m bench40m.baseline --exact-run RUN [--level 40 --threads 32] [--limit N | --tiles T ...]

The comparison point for every compressed first pass: no candidates and no re-rank, the exact score of all cells
(sign(v) v^2 / 127.5^2 de-quantisation, dataset README https://developers.google.com/earth-engine/guides/aef_on_gcs_readme,
folded into the query). A scan is one pass over the int8 rows that stores every score (float32, reused buffer) and a
per-block score histogram; the bin of the c-th score then selects the candidates from the stored scores (4 B per
row read, not 64), which are exactly ordered (score descending, rank ascending).
The int8 scan is bound by memory bandwidth from ~16 threads on c4d-highmem-64 (results/phaseA-machinefit-*), so
32 threads is the default. Run on an otherwise idle machine: the load average is recorded.
"""

import argparse
import json
import os
import time
from pathlib import Path

import numba
import numpy as np

from bench40m import firstpass, layersel, runinfo
from bench40m.machinefit import blocks, load_valid_rows
from bench40m.sweep import KS, recall_at, rss_mb
from earthgrep.config import Settings
from earthgrep_index.layerview import SCALE

NBINS = 1024
LO, HI = -1.05, 1.05  # scores of unit vectors lie in [-1, 1]; the margin absorbs quantisation
BLOCK = 1 << 18


# fastmath vectorises the 64-term reduction over the row.
@numba.njit(inline="always", fastmath=True)
def _score(rows: np.ndarray, r: int, qs: np.ndarray) -> np.float32:
    s = np.float32(0.0)
    for j in range(rows.shape[1]):
        v = np.float32(rows[r, j])
        s += qs[j] * v * abs(v)
    return s


@numba.njit(inline="always")
def _bin(s: np.float32, lo: float, width: float, nbins: int) -> int:
    return min(max(int((s - lo) / width), 0), nbins - 1)


@numba.njit(parallel=True, fastmath=True, cache=True)
def _score_hist(
    rows: np.ndarray,
    starts: np.ndarray,
    ends: np.ndarray,
    qs: np.ndarray,
    lo: float,
    width: float,
    nbins: int,
    scores: np.ndarray,
) -> np.ndarray:
    """The one pass over the int8 rows: every score into `scores`, and a score histogram per block."""
    h = np.zeros((len(starts), nbins), np.int32)
    for i in numba.prange(len(starts)):
        for r in range(starts[i], ends[i]):
            s = _score(rows, r, qs)
            scores[r] = s
            h[i, _bin(s, lo, width, nbins)] += 1
    return h


@numba.njit(parallel=True, fastmath=True, cache=True)  # same flags as _score_hist, so _bin is the same code
def _collect(
    scores: np.ndarray,
    starts: np.ndarray,
    ends: np.ndarray,
    lo: float,
    width: float,
    nbins: int,
    b: int,
    base: np.ndarray,
    pos: np.ndarray,
    out: np.ndarray,
    written: np.ndarray,
) -> None:
    """Rows whose stored score falls in bin b or above, into each block's slots (4 B per row read, not 64)."""
    for i in numba.prange(len(starts)):
        w, end = base[i], base[i + 1]
        for r in range(starts[i], ends[i]):
            s = scores[r]
            if _bin(s, lo, width, nbins) >= b:
                if w < end:
                    pos[w] = r
                    out[w] = s
                w += 1
        written[i] = w - base[i]


def int8_top(
    rows: np.ndarray, qs: np.ndarray, c: int, block: int = BLOCK, scores: np.ndarray | None = None
) -> tuple[np.ndarray, np.ndarray]:
    """Top-c (row ranks, exact scores) of q . x over int8 rows; qs = q / 127.5^2. `scores` is a float32 buffer of
    len(rows), reused across queries so its pages are not faulted in again for every query."""
    n = len(rows)
    buf = np.empty(n, np.float32) if scores is None else scores
    starts, ends = blocks(n, block)
    width = (HI - LO) / NBINS
    h = _score_hist(rows, starts, ends, qs, LO, width, NBINS, buf)
    above = np.cumsum(h.sum(axis=0)[::-1])
    b = NBINS - 1 - int(np.searchsorted(above, min(c, n)))
    counts = h[:, b:].sum(axis=1).astype(np.int64)
    base = np.concatenate([[0], np.cumsum(counts)])
    pos = np.empty(int(base[-1]), np.int64)
    got = np.empty(int(base[-1]), np.float32)
    written = np.zeros(len(starts), np.int64)
    _collect(buf, starts, ends, LO, width, NBINS, b, base, pos, got, written)
    if not np.array_equal(written, counts):
        raise AssertionError("the collect pass binned rows differently from the histogram pass")
    best = np.lexsort((pos, -got))[:c]
    return pos[best], got[best]


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--exact-run", required=True)
    p.add_argument("--data-dir", type=Path, default=Settings().data_dir)
    p.add_argument("--year", type=int, default=2024)
    p.add_argument("--level", type=int, default=40)
    p.add_argument("--threads", type=int, default=32, help="numba threads of the scan")
    p.add_argument("--load-threads", type=int, default=32)
    layersel.add_args(p)
    args = p.parse_args()
    runinfo.check_run(args.data_dir, args.exact_run, args.level)
    layer = layersel.open_layer(args.data_dir / "layers" / str(args.year) / f"l{args.level}", args.limit, args.tiles)
    ex = dict(np.load(args.data_dir / "runs" / args.exact_run / "exact.npz"))
    if list(ex["tile_ids"]) != layer.tile_ids:
        raise ValueError("exact run was computed on other tiles than this layer")
    params = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    run_id, run_dir = runinfo.start(params, args.data_dir, "baseline")
    load_before = os.getloadavg()
    vi = firstpass.valid_index_cached(
        layer, firstpass.valid_index_path(args.data_dir, args.level, layersel.subset_tag(args.limit, args.tiles))
    )
    rss0 = rss_mb()
    t0 = time.time()
    rows = load_valid_rows(layer, args.load_threads)
    load_s = time.time() - t0
    rss1 = rss_mb()
    numba.set_num_threads(args.threads)
    scores = np.zeros(len(rows), np.float32)  # allocated and touched once, outside every timing
    int8_top(rows[:10_000], (ex["q"][0] * SCALE).astype(np.float32), 10, block=1000)  # compile, untimed
    queries = []
    for j, qid in enumerate(ex["query_ids"].tolist()):
        qs = (ex["q"][j] * SCALE).astype(np.float32)
        per_k = {}
        for k in KS:
            t1 = time.perf_counter()
            ranks, _ = int8_top(rows, qs, k, scores=scores)
            secs = time.perf_counter() - t1
            tiles, offs = firstpass.rank_to_cell(vi, ranks)
            ids = (tiles.astype(np.int64) << 32) | offs
            per_k[str(k)] = {"s": round(secs, 4), "recall": recall_at(ids, ex["ids"][j], k)}
        queries.append({"query_id": qid, "per_k": per_k})
        print(json.dumps({"query_id": qid} | {k: v["s"] for k, v in per_k.items()}), flush=True)
    res = {
        "run_id": run_id,
        "exact_run": args.exact_run,
        "n_valid": len(rows),
        "bytes_in_ram": int(rows.nbytes),
        "load_s": round(load_s, 1),
        "rss_mb_before_load": round(rss0),
        "rss_mb_after_load": round(rss1),
        "threads": args.threads,
        "load_avg_before": load_before,
        "load_avg_after": os.getloadavg(),
        "queries": queries,
    }
    (run_dir / "baseline.json").write_text(json.dumps(res))
    runinfo.finish(run_dir, {"load_s": res["load_s"]})
    print(json.dumps({"run_id": run_id, "load_s": res["load_s"]}))


if __name__ == "__main__":
    main()
