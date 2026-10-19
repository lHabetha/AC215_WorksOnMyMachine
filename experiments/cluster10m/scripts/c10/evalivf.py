"""Step 4: IVF recall and latency on the subset, against the exact reference (bench40m.exact on the same tiles).

    python -m c10.evalivf --label k65536 --centroids DIR/centroids-k65536.npy --exact RUN_DIR/exact.npz

IVF: the clusters of a query are ranked by centroid . query; the first clusters whose cells add up to at least
SHARE of the subset's valid cells are scanned, every scanned cell is scored exactly (int8, README de-quantisation:
the exact re-rank of bench-40m), and the top K returned. Recall@K (tie-aware): a returned cell counts when its exact
score is >= the exact K-th score, so with all scanned cells scored exactly recall@K = min(K, #cells of the exact
list scoring >= s_K that lie in a scanned cluster) / K. Recall is computed that way for every share; the timed scans
(cold page cache per share: caches dropped once, then all queries in turn) re-derive it from their own top K
as a check. Cluster sizes: from the subset's assignments.
"""

import argparse
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from c10.assign import layer_and_subset, size_stats
from c10.common import DATA, log, upload, write_json

SHARES = (0.0005, 0.001, 0.002, 0.004, 0.01)
KS = (50, 1000)
SCALE = np.float32(1 / 127.5**2)
SCAN_CELLS = 1 << 22  # cells per scan task


class Clusters:
    def __init__(self, label: str, n_tiles: int) -> None:
        work = DATA / "work" / f"assign-{label}"
        self.a = [np.load(work / f"a-{t:04d}.npy") for t in range(n_tiles)]
        self.valid = [np.load(DATA / "work" / "valid" / f"{t:04d}.npy") for t in range(n_tiles)]

    def of(self, ids: np.ndarray) -> np.ndarray:
        t, o = ids >> 32, ids & 0xFFFFFFFF
        out = np.empty(len(ids), np.int64)
        for tt in np.unique(t):
            sel = t == tt
            v = self.valid[int(tt)]
            loc = np.searchsorted(v, o[sel])
            if (v[np.minimum(loc, len(v) - 1)] != o[sel]).any():
                raise ValueError("exact id not among the valid cells")
            out[sel] = self.a[int(tt)][loc]
        return out


def probe(cents: np.ndarray, q: np.ndarray, sizes: np.ndarray, share: float) -> tuple[np.ndarray, int]:
    order = np.argsort(-(cents @ q), kind="stable")
    cum = np.cumsum(sizes[order])
    m = int(np.searchsorted(cum, share * cum[-1])) + 1
    return order[:m], int(cum[m - 1])


def tie_recall(ids: np.ndarray, scores: np.ndarray, k: int, hit: np.ndarray) -> tuple[float, int]:
    """hit[i]: exact-list cell i was scanned. Returns (recall@k, cells tied at or above s_k)."""
    good = scores >= scores[k - 1]
    return min(k, int((good & hit).sum())) / k, int(good.sum())


def scan(vec: np.ndarray, ids: np.ndarray, offsets: np.ndarray, clusters: np.ndarray, q: np.ndarray, k: int,
         pool: ThreadPoolExecutor) -> tuple[np.ndarray, np.ndarray]:
    qs = (q * SCALE).astype(np.float32)
    ranges = []
    for c in clusters:
        a, b = int(offsets[c]), int(offsets[c + 1])
        for s in range(a, b, SCAN_CELLS):
            ranges.append((s, min(b, s + SCAN_CELLS)))

    def part(r: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
        f = np.asarray(vec[r[0] : r[1]]).astype(np.float32)
        f *= np.abs(f)
        s = f @ qs
        top = np.argpartition(-s, min(k, len(s) - 1))[:k] if len(s) > k else np.arange(len(s))
        return np.asarray(ids[r[0] : r[1]])[top], s[top]

    parts = list(pool.map(part, ranges))
    all_ids = np.concatenate([p[0] for p in parts])
    all_s = np.concatenate([p[1] for p in parts])
    o = np.lexsort((all_ids, -all_s))[:k]
    return all_ids[o], all_s[o]


def drop_caches() -> bool:
    r = subprocess.run(["sudo", "sh", "-c", "sync; echo 3 > /proc/sys/vm/drop_caches"], capture_output=True)
    return r.returncode == 0


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--label", required=True)
    p.add_argument("--centroids", type=Path, required=True)
    p.add_argument("--exact", type=Path, required=True)
    p.add_argument("--threads", type=int, default=32)
    p.add_argument("--no-latency", action="store_true")
    args = p.parse_args()
    layer, _ = layer_and_subset()
    ex = np.load(args.exact)
    if list(ex["tile_ids"]) != layer.tile_ids:
        raise ValueError("the exact run was made on other tiles")
    cents = np.load(args.centroids).astype(np.float32)
    sizes = np.load(DATA / "work" / f"assign-{args.label}" / "sizes.npy")
    n = int(sizes.sum())
    cl = Clusters(args.label, len(layer.tiles))
    qids = [str(x) for x in ex["query_ids"]]
    per_query = {}
    for j, qid in enumerate(qids):
        ids, sc = ex["ids"][j], ex["scores"][j]
        keep = ids >= 0
        ids, sc = ids[keep], sc[keep]
        cells_cl = cl.of(ids)
        q = ex["q"][j].astype(np.float32)
        row = {}
        for share in SHARES:
            probed, scanned = probe(cents, q, sizes, share)
            hit = np.isin(cells_cl, probed)
            row[str(share)] = {"clusters": len(probed), "scanned_share": round(scanned / n, 6)}
            for k in KS:
                r, ties = tie_recall(ids, sc, k, hit)
                row[str(share)][f"recall@{k}"] = round(r, 4)
                row[str(share)][f"tied_at_{k}"] = ties
        per_query[qid] = row
    summary = {
        str(s): {f"recall@{k}": {"mean": round(float(np.mean([per_query[q][str(s)][f"recall@{k}"] for q in qids])), 4),
                                 "median": round(float(np.median([per_query[q][str(s)][f"recall@{k}"] for q in qids])), 4),
                                 "min": round(float(np.min([per_query[q][str(s)][f"recall@{k}"] for q in qids])), 4)}
                 for k in KS} | {"clusters_median": int(np.median([per_query[q][str(s)]["clusters"] for q in qids]))}
        for s in SHARES
    }
    res = {"label": args.label, "k": len(cents), "n_valid": n, "queries": len(qids), "shares": SHARES,
           "summary": summary, "sizes": size_stats(sizes), "per_query": per_query}
    out = DATA / "work" / f"eval-{args.label}"
    write_json(out / "eval.json", res)
    log("recall", **{s: v for s, v in summary.items()})
    lay = DATA / "work" / f"layout-{args.label}"
    if not args.no_latency and (lay / "layout.json").exists():
        vec = np.load(lay / "vectors.npy", mmap_mode="r")
        ids_l = np.load(lay / "ids.npy", mmap_mode="r")
        offsets = np.load(lay / "offsets.npy")
        lat = {}
        with ThreadPoolExecutor(args.threads) as pool:
            for share in SHARES:
                dropped = drop_caches()
                times, mismatch = [], 0
                for j, qid in enumerate(qids):
                    q = ex["q"][j].astype(np.float32)
                    t0 = time.time()
                    probed, _ = probe(cents, q, sizes, share)
                    got_ids, _ = scan(vec, ids_l, offsets, probed, q, max(KS), pool)
                    times.append(time.time() - t0)
                    ids, sc = ex["ids"][j], ex["scores"][j]
                    keep = ids >= 0
                    ids, sc = ids[keep], sc[keep]
                    for k in KS:
                        good = set(ids[sc >= sc[k - 1]].tolist())
                        r = min(k, len(good & set(got_ids[:k].tolist()))) / k
                        if abs(r - per_query[qid][str(share)][f"recall@{k}"]) > 0.02:
                            mismatch += 1
                lat[str(share)] = {"median_ms": round(1000 * float(np.median(times))),
                                   "p90_ms": round(1000 * float(np.percentile(times, 90))),
                                   "p95_ms": round(1000 * float(np.percentile(times, 95))),
                                   "times_ms": [round(1000 * t) for t in times],
                                   "first_query_ms": round(1000 * times[0]), "caches_dropped": dropped,
                                   "recall_check_mismatches": mismatch}
                log("latency", share=share, **lat[str(share)])
        res["latency"] = lat | {"threads": args.threads, "note": "page cache dropped once per share, then all "
                                "queries in turn (later queries may reuse cached clusters)"}
        write_json(out / "eval.json", res)
    upload(out / "eval.json", f"eval-{args.label}/eval.json")
    log("done", label=args.label)


if __name__ == "__main__":
    main()
