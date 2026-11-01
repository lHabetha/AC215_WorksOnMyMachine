"""Keyframe + changed cells: keep 2025 in full and, for each older year, only the cells whose vector moved below a
cosine threshold from 2025. How much storage does that save, and how much does it change search results?

    uv run python -m multiyear_ne.keyframe $EG_WORK/<score run_id> [--taus 0.90 0.95 0.98] [--n-centroids 20]

For year Y < 2025 the approximate vector of a cell is v_Y if cos(v_Y, v_2025) < tau, else v_2025 (the stored
keyframe). Queries: the fixed held-out solar query of the score run, plus --n-centroids random 2025 k-means centroids
among clusters with at least 1,000 New England cells (common land-cover types; queries a seed set would produce look
like these). Over all New England cells and every year 2017-2024 it reports, per query and tau:
  recall@K  = |top-K cells exact  ∩  top-K cells approximate| / K, for K = 100, 1,000, 10,000;
  score error = mean |approx - exact| score over the exact top 1,000 cells;
  exact gap = how much lower the approximate top 1,000 scores by exact score than the true top 1,000 (for dense
              land covers, recall is low because near-ties reshuffle; the gap says whether the list got worse);
  kept      = share of the year's cells stored (cos < tau).
And for the solar query, the change check of multiyear_ne.first at USPVDB sites (AUC of s_B - s_A new vs stable,
the "solar in B, not in A" rule), exact vs approximate. Writes $EG_WORK/keyframe-<run_id>.json.
"""

import argparse
import json
import time
from pathlib import Path

import numpy as np

from earthgrep.aef import decode
from earthgrep.runlog import get_logger, run
from multiyear_ne.first import WINDOWS, auc
from multiyear_ne.layers import NE, WORK, YEARS, Shard, build_dir
from multiyear_ne.truth import footprints

log = get_logger("multiyear-ne")
KEY = YEARS[-1]
KS = (100, 1_000, 10_000)
CHUNK = 1 << 21


def pick_queries(
    score_run: Path, n_centroids: int, seed: int, regions: tuple[str, ...] = NE
) -> tuple[np.ndarray, list[str]]:
    meta = json.loads((score_run / "seeds.json").read_text())
    d = build_dir(KEY)
    centroids = np.fromfile(d / "centroids.f32", dtype="<f4").reshape(-1, 64)
    counts = sum(Shard(KEY, r).offsets[:, 1] for r in regions)
    eligible = np.flatnonzero(counts >= 1_000)
    pick = np.sort(np.random.default_rng(seed).choice(eligible, size=n_centroids, replace=False))
    q = np.vstack([np.asarray(meta["q"], np.float32), centroids[pick]])
    q /= np.linalg.norm(q, axis=1, keepdims=True)
    return q.astype(np.float32), ["solar", *(f"centroid-{c}" for c in pick)]


def load(year: int, regions: tuple[str, ...] = NE) -> tuple[np.ndarray, list[np.ndarray]]:
    """(ids [N] in NE order, sorted within each region; int8 vectors per region in the same order)."""
    got = [Shard(year, r).sorted() for r in regions]
    return np.concatenate([i for i, _ in got]), [v for _, v in got]


def scores_and_cos(
    vecs: list[np.ndarray], q: np.ndarray, key_vecs: list[np.ndarray] | None
) -> tuple[np.ndarray, np.ndarray | None]:
    """(scores [N, Q] of every New England cell in NE order, cos to the keyframe [N], or None without a keyframe)."""
    scores, cos = [], []
    for k, v in enumerate(vecs):
        s = np.empty((len(v), len(q)), np.float32)
        c = np.empty(len(v), np.float32)
        for i in range(0, len(v), CHUNK):
            dv = decode(v[i : i + CHUNK])
            s[i : i + CHUNK] = dv @ q.T
            if key_vecs is not None:
                c[i : i + CHUNK] = np.einsum("ij,ij->i", dv, decode(key_vecs[k][i : i + CHUNK]))
        scores.append(s)
        cos.append(c)
    return np.concatenate(scores), (np.concatenate(cos) if key_vecs is not None else None)


def ranked(x: np.ndarray, k: int) -> np.ndarray:
    """Indices of the k largest values, best first (so every shorter top list is a prefix)."""
    idx = np.argpartition(-x, k)[:k]
    return idx[np.argsort(-x[idx], kind="stable")]


def recalls(a: np.ndarray, b: np.ndarray) -> dict[str, float]:
    """recall@K of ranked list b against ranked list a, for every K in KS."""
    return {str(k): len(np.intersect1d(a[:k], b[:k], assume_unique=True)) / k for k in KS}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("score_run", type=Path)
    p.add_argument("--taus", type=float, nargs="+", default=[0.90, 0.95, 0.98])
    p.add_argument("--n-centroids", type=int, default=20)
    p.add_argument("--seed", type=int, default=0)
    args = p.parse_args()
    with run() as run_id:
        q, names = pick_queries(args.score_run, args.n_centroids, args.seed)
        t0 = time.time()
        ids, key_vecs = load(KEY)
        key_scores, _ = scores_and_cos(key_vecs, q, None)
        log.info("keyframe scored", extra={"cells": len(ids), "queries": len(q), "s": round(time.time() - t0)})

        # USPVDB sites -> rows of the NE-order arrays (for the solar change check)
        order = np.argsort(ids)
        sites = footprints("uspvdb")
        rows = []
        for cells in sites["cells"]:
            i = np.minimum(np.searchsorted(ids[order], cells), len(ids) - 1)
            rows.append(order[i[ids[order][i] == cells]])
        ok = np.array([len(r) > 0 for r in rows])
        traj = {"exact": np.zeros((len(rows), len(YEARS))), **{t: np.zeros((len(rows), len(YEARS))) for t in args.taus}}
        for s, r in enumerate(rows):
            if len(r):
                traj["exact"][s, -1] = key_scores[r, 0].mean()
                for t in args.taus:
                    traj[t][s, -1] = traj["exact"][s, -1]

        res: dict = {
            "run_id": run_id,
            "score_run": str(args.score_run),
            "queries": names,
            "taus": args.taus,
            "ks": list(KS),
            "years": {},
        }
        for y, year in enumerate(YEARS[:-1]):
            t0 = time.time()
            year_ids, vecs = load(year)
            if not np.array_equal(year_ids, ids):
                raise SystemExit(f"{year}: cell ids differ from {KEY}; run multiyear_ne.check")
            ex, cos = scores_and_cos(vecs, q, key_vecs)
            del vecs
            assert cos is not None
            yr: dict = {"kept": {str(t): float((cos < t).mean()) for t in args.taus}, "queries": {}}
            for j, name in enumerate(names):
                ex_rank = ranked(ex[:, j], KS[-1])
                e1000 = ex_rank[:1_000]
                per = {}
                for t in args.taus:
                    ap = np.where(cos < t, ex[:, j], key_scores[:, j])
                    ap_rank = ranked(ap, KS[-1])
                    per[str(t)] = {
                        "recall": recalls(ex_rank, ap_rank),
                        "score_err_top1000": float(np.abs(ap[e1000] - ex[e1000, j]).mean()),
                        # quality of the approximate top 1,000 judged by exact scores: the drop in mean exact score
                        # vs the true top 1,000, and that drop as a share of the true top 1,000's score range
                        "exact_gap_top1000": float(ex[e1000, j].mean() - ex[ap_rank[:1_000], j].mean()),
                        "exact_range_top1000": float(ex[e1000[0], j] - ex[e1000[-1], j]),
                    }
                    if j == 0:
                        for s, r in enumerate(rows):
                            if len(r):
                                traj[t][s, y] = ap[r].mean()
                if j == 0:
                    for s, r in enumerate(rows):
                        if len(r):
                            traj["exact"][s, y] = ex[r, 0].mean()
                yr["queries"][name] = per
            res["years"][str(year)] = yr
            log.info("year done", extra={"year": year, "kept": yr["kept"], "s": round(time.time() - t0)})
            del ex, cos

        meta = json.loads((args.score_run / "seeds.json").read_text())
        line = np.array(
            [np.percentile([m for m in meta["calibration"][str(y)]["seed_mean"] if m is not None], 10) for y in YEARS]
        )
        yrs = sites["year"].to_numpy()
        res["solar_change"] = {}
        for label, t in [("exact", traj["exact"]), *((str(k), traj[k]) for k in args.taus)]:
            out = {}
            for name, (a, b, state) in WINDOWS.items():
                sel = ok & (sites["state"].to_numpy() == state) if state else ok
                new, stable = sel & (yrs > a) & (yrs < b), sel & (yrs < a)
                ia, ib = a - YEARS[0], b - YEARS[0]
                d = t[:, ib] - t[:, ia]
                flag = (t[:, ib] >= line[ib]) & (t[:, ia] < line[ia])
                out[name] = {
                    "auc_delta": auc(d[new], d[stable]),
                    "flagged_new": float(flag[new].mean()),
                    "flagged_stable": float(flag[stable].mean()),
                }
            res["solar_change"][label] = out
        WORK.mkdir(parents=True, exist_ok=True)
        path = WORK / f"keyframe-{run_id}.json"
        path.write_text(json.dumps(res, indent=1))
        print(path)


if __name__ == "__main__":
    main()
