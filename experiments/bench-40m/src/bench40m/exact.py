"""Exact reference (PLAN Task 8): one pass over the int8 layer scoring ALL queries, keeping the top-N cells per
query and a histogram of every valid cell's score. Every recall number in the benchmark is measured against it.

    python -m bench40m.exact --seeds seeds/seeds-v1.json [--year 2024 --level 40 --top-n 100000 --workers 12]
                             [--limit N] [--data-dir /mnt/data]

Scores are full 64-d float32 dot products with the README de-quantisation, computed as (v * |v|) . (q / 127.5**2)
(earthgrep_index.layerview.dequantise_rows: the same values as ((v/127.5)**2) * sign(v), without a gather).
"""

import argparse
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from bench40m import runinfo
from bench40m.seeds import load_seeds, query_vectors
from bench40m.topk import merge_top
from earthgrep.aef import MASKED
from earthgrep.config import Settings
from earthgrep_index.layerview import SCALE, LayerView, internal_ids

CHUNK = 1 << 20  # cells per block: 64 MB int8, 256 MB float32, 4 MB x nq scores per worker
SHARDS_PER_WORKER = 4  # smaller shards balance the load (coastal tiles are mostly masked) and resume finer


def _scan_shard(layer: LayerView, tiles: list[int], qs: np.ndarray, top_n: int, bins: np.ndarray, chunk: int) -> dict:
    nq, nb = len(qs), len(bins) - 1
    lo, width = float(bins[0]), float(bins[1] - bins[0])
    ids = [np.empty(0, np.int64) for _ in range(nq)]
    scores = [np.empty(0, np.float32) for _ in range(nq)]
    hist = np.zeros(nq * nb, np.int64)
    n_valid = 0
    for t in tiles:
        vectors = layer.vectors(t)
        for start in range(0, len(vectors), chunk):
            block = np.asarray(vectors[start : start + chunk])
            ok = block[:, 0] != MASKED  # masked cells are -128 in every channel (README)
            if not ok.any():
                continue
            f = block[ok].astype(np.float32)
            f *= np.abs(f)
            s = f @ qs.T  # (n, nq) float32
            cell_ids = internal_ids(t, start + np.flatnonzero(ok))
            b = np.clip(((s - lo) / width).astype(np.int32), 0, nb - 1)
            hist += np.bincount((b + np.arange(nq, dtype=np.int32) * nb).ravel(), minlength=nq * nb)
            for j in range(nq):
                ids[j], scores[j] = merge_top(ids[j], scores[j], cell_ids, s[:, j], top_n)
            n_valid += int(ok.sum())
    width_n = max(len(x) for x in ids)
    pad_ids = np.full((nq, width_n), -1, np.int64)
    pad_scores = np.full((nq, width_n), -np.inf, np.float32)
    for j in range(nq):
        pad_ids[j, : len(ids[j])], pad_scores[j, : len(scores[j])] = ids[j], scores[j]
    return {"ids": pad_ids, "scores": pad_scores, "hist": hist.reshape(nq, nb), "n_valid": n_valid}


def shard_groups(n_tiles: int, workers: int) -> list[list[int]]:
    """Contiguous tile ranges, one per shard. Part of the fingerprint: shards of another partition must not mix."""
    return [g.tolist() for g in np.array_split(np.arange(n_tiles), min(n_tiles, workers * SHARDS_PER_WORKER))]


def _fingerprint(
    layer: LayerView, q: np.ndarray, top_n: int, bins: np.ndarray, chunk: int, groups: list[list[int]]
) -> str:
    h = hashlib.sha256()
    for part in (
        q.astype(np.float32).tobytes(),
        bins.astype(np.float64).tobytes(),
        json.dumps([layer.tile_ids, top_n, chunk, groups]).encode(),
    ):
        h.update(part)
    return h.hexdigest()[:16]


def exact_scan(
    layer: LayerView, q: np.ndarray, top_n: int, bins: np.ndarray, workers: int, shard_dir: Path, chunk: int = CHUNK
) -> dict:
    """Top-N internal ids and scores per query (sorted, ties by smaller id) plus score histograms over valid cells.
    Each finished shard is saved to shard_dir and reused on a re-run with the same inputs (resume after a crash)."""
    if not np.allclose(np.diff(bins), bins[1] - bins[0]):
        raise ValueError("bins must be uniform")
    shard_dir = Path(shard_dir)
    shard_dir.mkdir(parents=True, exist_ok=True)
    groups = shard_groups(len(layer.tiles), workers)
    fp = _fingerprint(layer, q, top_n, bins, chunk, groups)
    fp_path = shard_dir / "fingerprint.txt"
    if fp_path.exists() and fp_path.read_text() != fp:
        raise ValueError(f"{shard_dir} holds shards of a different scan (fingerprint {fp_path.read_text()} != {fp})")
    fp_path.write_text(fp)
    qs = (np.asarray(q, np.float32) * SCALE).astype(np.float32)

    def run(i: int) -> dict:
        path = shard_dir / f"shard-{i:04d}.npz"
        if path.exists():
            z = np.load(path)
            return {k: z[k] if z[k].ndim else int(z[k]) for k in z.files} | {"reused": True}
        res = _scan_shard(layer, groups[i], qs, top_n, bins, chunk)
        tmp = path.with_suffix(".tmp.npz")
        np.savez(tmp, **res)
        tmp.replace(path)
        return res | {"reused": False}

    with ThreadPoolExecutor(workers) as pool:
        parts = list(pool.map(run, range(len(groups))))
    nq = len(q)
    ids = [np.empty(0, np.int64) for _ in range(nq)]
    scores = [np.empty(0, np.float32) for _ in range(nq)]
    for part in parts:
        for j in range(nq):
            keep = part["ids"][j] >= 0
            ids[j], scores[j] = merge_top(ids[j], scores[j], part["ids"][j][keep], part["scores"][j][keep], top_n)
    n_valid = sum(p["n_valid"] for p in parts)
    if n_valid != layer.n_valid:  # e.g. shards from another partition: never return a silently wrong reference
        raise ValueError(f"scanned {n_valid} valid cells, the layer has {layer.n_valid}")
    return {
        "ids": np.stack(ids),
        "scores": np.stack(scores),
        "hist": sum(p["hist"] for p in parts),
        "n_valid": n_valid,
        "shards": len(parts),
        "shards_reused": sum(p["reused"] for p in parts),
    }


# 0.001-wide score bins over [-1, 1]. De-quantised cells are only near-unit (self-matches score up to ~1.006), so
# scores outside the range are clipped into the end bins; bins are applied in float32, so a score within an ulp of
# an edge may land in the neighbouring bin.
BINS = np.linspace(-1.0, 1.0, 2001)
RANKS = (1, 100, 1_000, 10_000, 100_000)
KS = (100, 1_000, 10_000)


def queries_in_layer(seeds: dict, layer: LayerView) -> dict:
    """--limit mode keeps only the queries whose seeds all fall in the limited layer (and fails if none do)."""
    inside = set()
    for s in seeds["seeds"]:
        try:
            layer.locate(s["lat"], s["lon"])
            inside.add(s["seed_id"])
        except ValueError:
            continue
    kept = [q for q in seeds["queries"] if set(q["seed_ids"]) <= inside]
    if not kept:
        raise ValueError("no query has all its seeds inside the limited layer")
    return seeds | {"seeds": [s for s in seeds["seeds"] if s["seed_id"] in inside], "queries": kept}


def summarise(layer: LayerView, query_ids: list[str], res: dict) -> list[dict]:
    from bench40m.verify import out_of_band_ids

    rows = []
    for j, qid in enumerate(query_ids):
        n = len(res["ids"][j])
        ks = [k for k in KS if k <= n]
        oob = out_of_band_ids(layer, res["ids"][j][: max(ks)]) if ks else np.empty(0, bool)
        sc = res["scores"][j]
        rows.append(
            {
                "query_id": qid,
                "score_at_rank": {str(r): float(sc[r - 1]) for r in RANKS if r <= n},
                "out_of_band_share_in_top": {str(k): float(oob[:k].mean()) for k in ks},
                # cells in the list scoring exactly the K-th score (1 = no tie at the recall boundary)
                "ties_at_rank": {str(k): int((sc == sc[k - 1]).sum()) for k in ks},
                "cells_above": {
                    str(t): int(res["hist"][j][int(np.searchsorted(BINS, t)) :].sum()) for t in (0.9, 0.95)
                },
            }
        )
    return rows


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--seeds", type=Path, required=True)
    p.add_argument("--data-dir", type=Path, default=Settings().data_dir)
    p.add_argument("--year", type=int, default=2024)
    p.add_argument("--level", type=int, default=40)
    p.add_argument("--top-n", type=int, default=100_000)
    p.add_argument("--workers", type=int, default=12)
    p.add_argument("--limit", type=int, help="only the first N tiles (Mac smoke runs)")
    args = p.parse_args()
    layer_dir = args.data_dir / "layers" / str(args.year) / f"l{args.level}"
    layer = LayerView(layer_dir)
    if args.limit:
        layer = LayerView(layer_dir, tile_ids=layer.tile_ids[: args.limit])
    seeds = load_seeds(args.seeds)
    if args.limit:
        seeds = queries_in_layer(seeds, layer)
    query_ids, q = query_vectors(seeds, layer)
    params = vars(args) | {
        "data_dir": str(args.data_dir),
        "seeds": str(args.seeds),
        "seeds_version": seeds["version"],
        "tiles": len(layer.tiles),
        "queries": query_ids,
    }
    run_id, run_dir = runinfo.start(
        {k: str(v) if isinstance(v, Path) else v for k, v in params.items()}, args.data_dir, "exact"
    )
    fp = _fingerprint(layer, q, args.top_n, BINS, CHUNK, shard_groups(len(layer.tiles), args.workers))
    shard_dir = args.data_dir / "work" / f"exact-{fp}"
    t0 = time.time()
    res = exact_scan(layer, q, args.top_n, BINS, args.workers, shard_dir)
    scan_s = time.time() - t0
    arrays = {k: res[k] for k in ("ids", "scores", "hist", "n_valid")}
    np.savez(
        run_dir / "exact.npz",
        query_ids=np.array(query_ids),
        q=q,
        bins=BINS,
        tile_ids=np.array(layer.tile_ids),
        fingerprint=fp,
        **arrays,
    )
    cells = sum(t.n_cells for t in layer.tiles)
    summary = {
        "run_id": run_id,
        "n_valid": res["n_valid"],
        "cells_scanned": cells,
        "scan_s": round(scan_s, 1),
        "shards": res["shards"],
        "shards_reused": res["shards_reused"],
        # throughput only means something when every shard was read in this run (not resumed)
        "read_GB_s": round(cells * 64 / scan_s / 1e9, 2) if res["shards_reused"] == 0 else None,
        "queries": summarise(layer, query_ids, res),
    }
    (run_dir / "exact-summary.json").write_text(json.dumps(summary, indent=1))
    runinfo.finish(run_dir, {"scan_s": round(scan_s, 1)}, shard_dir=str(shard_dir))
    print(json.dumps({k: summary[k] for k in ("run_id", "n_valid", "scan_s", "read_GB_s", "shards_reused")}))


if __name__ == "__main__":
    main()
