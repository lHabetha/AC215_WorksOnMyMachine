"""Whole history or nothing: decide once per cell instead of per year, against the per-year keyframe (plan §4.1).

    uv run python -m multiyear_ne.history $EG_WORK/<score run_id> [--ts 0.02 0.03 0.05 0.10]

Two ways to store nine years of a cell when the newest year (2025) is always kept:
- **keyframe (per year)**, multiyear_ne.keyframe: year Y is stored where cos(v_Y, v_2025) < tau, else v_2025 stands in.
- **history (per cell)**, Linus's proposal (31 Oct): a cell that changes keeps all 9 vectors, a stable one keeps only
  2025 for every year. "Changes" by one of two scores:
    max change  max over 2017-2024 of 1 - cos(v_Y, v_2025); at threshold t this has the same worst case as the
                keyframe at tau = 1 - t (every stand-in is within cos 1 - t of the true vector), so storage at equal
                error is a fair comparison: the history set always contains the keyframe's stored (cell, year) pairs;
    spread      1 - |mean of the 9 unit vectors|; it also sees change that goes and comes back, but may miss a
                one-off (one clear-cut year moves the mean little). Thresholds are set so each spread variant keeps
                as many cells as the max-change variant at the same t.
Configurations per t: history by max change, history by spread, keyframe at tau = 1 - t (same worst case), keyframe
at the tau with the same storage as history by max change.

Pass 1 (per region): cos(v_Y, v_2025) for every cell and year, and the spread. Pass 2 (per year, as keyframe.py):
for the solar query and 20 random 2025 centroids (the keyframe run's queries, same seed), recall@K of the top cells
and the exact-score gap of the top 1,000 against exact search; the solar change check at USPVDB sites (T2, plan §6);
and T4 forest loss 2020 -> 2025 against Hansen (change.py's generic and delta_gated methods). Storage counts 72 bytes
per stored cell-year (int8 vector + uint64 id), as the index stores them. Writes $EG_WORK/history-<run_id>.json, .md.
"""

import argparse
import json
import time
from pathlib import Path

import numpy as np

from earthgrep.aef import decode
from earthgrep.runlog import get_logger, run
from multiyear_ne import change
from multiyear_ne.first import WINDOWS, auc
from multiyear_ne.keyframe import KS, load, pick_queries, ranked, recalls, scores_and_cos
from multiyear_ne.layers import NE, WORK, YEARS, Shard
from multiyear_ne.truth import footprints

log = get_logger("multiyear-ne")
KEY = YEARS[-1]
OLD = YEARS[:-1]
ROW_BYTES = 72
CHUNK = 1 << 21


def region_change(region: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(sorted ids [n], cos(v_Y, v_2025) float16 [8, n], spread float32 [n]) of one region."""
    ids, key = Shard(KEY, region).sorted()
    n = len(ids)
    cos = np.empty((len(OLD), n), np.float16)
    total = np.zeros((n, 64), np.float32)
    for i in range(0, n, CHUNK):
        total[i : i + CHUNK] = decode(key[i : i + CHUNK])
    for y, year in enumerate(OLD):
        y_ids, vecs = Shard(year, region).sorted()
        if not np.array_equal(y_ids, ids):
            raise SystemExit(f"{region} {year}: cell ids differ from {KEY}; run multiyear_ne.check")
        for i in range(0, n, CHUNK):
            d = decode(vecs[i : i + CHUNK])
            cos[y, i : i + CHUNK] = np.einsum("ij,ij->i", d, decode(key[i : i + CHUNK]))
            total[i : i + CHUNK] += d
        del vecs
    spread = (1 - np.linalg.norm(total, axis=1) / len(YEARS)).astype(np.float32)
    return ids, cos, spread


def keyframe_cells(cos: np.ndarray, tau: float) -> int:
    """Stored cell-years of the keyframe at tau, 2025 included."""
    return cos.shape[1] + int(sum((c < tau).sum() for c in cos))


def tau_for(cos: np.ndarray, target: int) -> float:
    """The smallest keyframe tau that stores at least `target` cell-years (bisection; storage grows with tau)."""
    lo, hi = 0.0, 1.0001
    for _ in range(30):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if keyframe_cells(cos, mid) < target else (lo, mid)
    return float(hi)


def configs(cos: np.ndarray, spread: np.ndarray, ts: list[float]) -> dict[str, dict]:
    """name -> {kind, param, per-year masks or one cell mask, cell-years stored}."""
    n = cos.shape[1]
    maxchange = 1 - cos.min(axis=0).astype(np.float32)
    out: dict[str, dict] = {}
    for t in ts:
        keep = maxchange > t
        cells = n + 8 * int(keep.sum())
        out[f"history-max-{t}"] = {"kind": "history", "score": "max change", "t": t, "cell": keep, "cells": cells}
        s_t = float(np.quantile(spread, 1 - keep.mean()))
        sp = spread > s_t
        out[f"history-spread-{t}"] = {
            "kind": "history", "score": "spread", "t": round(s_t, 6), "cell": sp, "cells": n + 8 * int(sp.sum()),
        }  # fmt: skip
        tau = round(1 - t, 4)
        out[f"keyframe-{tau}"] = {
            "kind": "keyframe",
            "tau": tau,
            "same": "worst case",
            "cells": keyframe_cells(cos, tau),
        }
        tau_s = tau_for(cos, cells)
        out[f"keyframe-eqstore-{t}"] = {
            "kind": "keyframe", "tau": tau_s, "same": f"storage as history-max-{t}",
            "cells": keyframe_cells(cos, tau_s),
        }  # fmt: skip
    return out


def stored(cfg: dict, cos_y: np.ndarray) -> np.ndarray:
    """Cells whose own year-Y vector is stored under this configuration."""
    return cfg["cell"] if cfg["kind"] == "history" else cos_y < cfg["tau"]


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("score_run", type=Path)
    p.add_argument("--ts", type=float, nargs="+", default=[0.02, 0.03, 0.05, 0.10])
    p.add_argument("--n-centroids", type=int, default=20)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--regions", nargs="+", default=list(NE), help="T2 and T4 need New England's truth: NE only")
    args = p.parse_args()
    regions = tuple(args.regions)
    truth = set(regions) == set(NE)
    with run() as run_id:
        # pass 1: per-cell change
        parts = []
        for region in regions:
            t0 = time.time()
            parts.append(region_change(region))
            log.info(
                "history pass 1", extra={"region": region, "cells": len(parts[-1][0]), "s": round(time.time() - t0)}
            )
        ids = np.concatenate([x[0] for x in parts])
        cos = np.concatenate([x[1] for x in parts], axis=1)
        spread = np.concatenate([x[2] for x in parts])
        n = len(ids)
        cfgs = configs(cos, spread, args.ts)
        res: dict = {
            "run_id": run_id,
            "regions": list(regions),
            "score_run": str(args.score_run),
            "cells": n,
            "full_cells": n * len(YEARS),
            "spread_quantiles": {str(q): float(np.quantile(spread, q)) for q in (0.5, 0.9, 0.99)},
            "max_change_quantiles": {str(q): float(np.quantile(1 - cos.min(axis=0), q)) for q in (0.5, 0.9, 0.99)},
            "configs": {
                k: {kk: vv for kk, vv in c.items() if kk != "cell"}
                | {"stored_share": c["cells"] / (n * len(YEARS)), "gb_9y": c["cells"] * ROW_BYTES / 1e9}
                | ({"cells_kept": float(c["cell"].mean())} if c["kind"] == "history" else {})
                for k, c in cfgs.items()
            },
            "years": {},
        }
        log.info("history configs", extra={k: round(v["stored_share"], 3) for k, v in res["configs"].items()})

        # pass 2: quality per year, as keyframe.py; the forest query rides along for T4
        q, names = pick_queries(args.score_run, args.n_centroids, args.seed, regions)
        if truth:  # the forest query rides along for T4
            cq, clines, _ = change.queries(0)
            forest_j = len(q)
            q = np.vstack([q, cq[change.CONCEPTS.index("forest")][None, :]])
        load_ids, key_vecs = load(KEY, regions)
        if not np.array_equal(load_ids, ids):
            raise SystemExit("cell order differs between passes")
        key_scores, _ = scores_and_cos(key_vecs, q, None)

        order = np.argsort(ids)
        sites = footprints("uspvdb") if truth else footprints("uspvdb").iloc[:0]
        rows = []
        for cells in sites["cells"]:
            i = np.minimum(np.searchsorted(ids[order], cells), len(ids) - 1)
            rows.append(order[i[ids[order][i] == cells]])
        ok = np.array([len(r) > 0 for r in rows])
        labels = ["exact", *cfgs]
        traj = {k: np.zeros((len(rows), len(YEARS))) for k in labels}
        for s, r in enumerate(rows):
            if len(r):
                for k in labels:
                    traj[k][s, -1] = key_scores[r, 0].mean()

        t4 = {}
        lab4 = np.concatenate([change.labels(r, x[0])["T4"] for r, x in zip(NE, parts, strict=True)]) if truth else None
        del parts
        rng = np.random.default_rng(0)
        for y, year in enumerate(OLD):
            t0 = time.time()
            _, vecs = load(year, regions)
            ex, _ = scores_and_cos(vecs, q, None)
            del vecs
            yr: dict = {"stored": {}, "queries": {}}
            masks = {k: stored(c, cos[y]) for k, c in cfgs.items()}
            for k, m in masks.items():
                yr["stored"][k] = float(m.mean())
            for j, name in enumerate(names):
                ex_rank = ranked(ex[:, j], KS[-1])
                e1000 = ex_rank[:1_000]
                per = {}
                for k, m in masks.items():
                    ap = np.where(m, ex[:, j], key_scores[:, j])
                    ap_rank = ranked(ap, KS[-1])
                    per[k] = {
                        "recall": recalls(ex_rank, ap_rank),
                        "exact_gap_top1000": float(ex[e1000, j].mean() - ex[ap_rank[:1_000], j].mean()),
                        "exact_range_top1000": float(ex[e1000[0], j] - ex[e1000[-1], j]),
                    }
                    if j == 0:
                        for s, r in enumerate(rows):
                            if len(r):
                                traj[k][s, y] = ap[r].mean()
                if j == 0:
                    for s, r in enumerate(rows):
                        if len(r):
                            traj["exact"][s, y] = ex[r, 0].mean()
                yr["queries"][name] = per
            if truth and year == change.TASKS["T4"]["a"]:  # T4: forest lost 2020 -> 2025, B = 2025 is exact everywhere
                line = clines["forest"][year]
                b_f = key_scores[:, forest_j]
                for k, m in {"exact": np.ones(n, bool), **masks}.items():
                    a_f = np.where(m, ex[:, forest_j], b_f)
                    generic = np.where(m, 1 - cos[y].astype(np.float32), 0).astype(np.float32)
                    gated = np.where(a_f >= line, a_f - b_f, change.OFF).astype(np.float32)
                    t4[k] = {
                        "generic": change.metrics(generic, lab4, change.NEGATIVES["T4"], rng),
                        "delta_gated": change.metrics(gated, lab4, change.NEGATIVES["T4"], rng),
                    }
            res["years"][str(year)] = yr
            log.info("history pass 2", extra={"year": year, "s": round(time.time() - t0)})
            del ex
        res["T4"] = t4

        meta = json.loads((args.score_run / "seeds.json").read_text())
        line_y = np.array(
            [np.percentile([m for m in meta["calibration"][str(y)]["seed_mean"] if m is not None], 10) for y in YEARS]
        )
        yrs = sites["year"].to_numpy()
        res["T2"] = {}
        for k in labels if truth else []:
            out = {}
            for name, (a, b, state) in WINDOWS.items():
                sel = ok & (sites["state"].to_numpy() == state) if state else ok
                new, old = sel & (yrs > a) & (yrs < b), sel & (yrs < a)
                ia, ib = a - YEARS[0], b - YEARS[0]
                d = traj[k][:, ib] - traj[k][:, ia]
                flag = (traj[k][:, ib] >= line_y[ib]) & (traj[k][:, ia] < line_y[ia])
                out[name] = {
                    "auc_delta": auc(d[new], d[old]),
                    "flagged_new": float(flag[new].mean()),
                    "flagged_stable": float(flag[old].mean()),
                }
            res["T2"][k] = out
        WORK.mkdir(parents=True, exist_ok=True)
        path = WORK / f"history-{run_id}.json"
        path.write_text(json.dumps(res, indent=1))
        path.with_suffix(".md").write_text(table(res))
        print(path)


def summary(res: dict, k: str) -> dict[str, float]:
    """Medians and means over years and queries for one configuration."""
    solar, lc_r, lc_loss = [], [], []
    for yr in res["years"].values():
        for name, per in yr["queries"].items():
            x = per[k]
            if name == "solar":
                solar.append(x["recall"]["1000"])
            else:
                lc_r.append(x["recall"]["1000"])
                lc_loss.append(x["exact_gap_top1000"] / max(x["exact_range_top1000"], 1e-9))
    return {
        "solar_mean": float(np.mean(solar)),
        "solar_min": float(np.min(solar)),
        "lc_recall": float(np.median(lc_r)),
        "lc_loss": float(np.median(lc_loss)),
    }


def table(res: dict) -> str:
    lines = [
        f"# Whole history or nothing vs per-year keyframe, run {res['run_id']}",
        "",
        f"{', '.join(res.get('regions', ['New England']))}: {res['cells']:,} cells; full nine years "
        f"{res['full_cells'] * ROW_BYTES / 1e9:.1f} GB."
        + (
            f" Exact search: T4 generic P@10k {res['T4']['exact']['generic']['precision']['10000']:.1%}, T2b AUC "
            f"{res['T2']['exact']['T2b']['auc_delta']:.2f}."
            if res.get("T4")
            else ""
        ),
        "",
        "| configuration | cells with history | stored, 9 years | GB | solar R@1k mean (min) | land-cover R@1k med "
        "| land-cover quality loss med | T2b AUC | T4 generic P@10k / R@P | T4 delta_gated P@10k |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for k, c in res["configs"].items():
        s = summary(res, k)
        t4, t2 = res["T4"].get(k), res["T2"].get(k, {}).get("T2b")
        kept = f"{c['cells_kept']:.1%}" if "cells_kept" in c else "—"
        name = k + (f" (tau {c['tau']})" if c["kind"] == "keyframe" else f" (t {c['t']})")
        lines.append(
            f"| {name} | {kept} | {c['stored_share']:.1%} | {c['gb_9y']:.1f} | {s['solar_mean']:.0%} "
            f"({s['solar_min']:.0%}) | {s['lc_recall']:.0%} | {s['lc_loss']:.0%} | "
            + (f"{t2['auc_delta']:.2f} | " if t2 else "— | ")
            + (
                f"{t4['generic']['precision']['10000']:.1%} / {t4['generic']['recall_at_p']:.1%} | "
                f"{t4['delta_gated']['precision']['10000']:.1%} |"
                if t4
                else "— | — |"
            )
        )
    lines += [
        "",
        "Recall and quality loss against exact per-year search, over years 2017-2024 (solar: mean and worst year; "
        "land cover: median over 20 centroid queries x 8 years). Quality loss = drop in mean exact score of the top "
        "1,000 as a share of the exact top 1,000's score range. keyframe-eqstore-t has the storage of history-max-t.",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
