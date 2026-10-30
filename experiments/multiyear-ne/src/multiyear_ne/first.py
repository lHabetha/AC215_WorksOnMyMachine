"""First look at known footprints: do the per-year scores of USPVDB sites show when each was built? (plan §6)

    uv run python -m multiyear_ne.first $EG_WORK/<score run_id> [--pct 10]

Not the search metrics of §6.3 (no site growing, no ranking over all cells yet). This asks the prior question at
the places where we know the answer: a site counts as "is solar in year Y" when the mean score of its cells is at least
the --pct percentile of the seeds' own mean scores in Y (plan §4 step 3). Reports, with the D11 year rule:
  T1  per year: share of operating sites above the line, share of not-yet-built sites above it, and how many
      background cells of New England are above it (the competition a search would face);
  T2  per window: AUC of s_B - s_A for new vs stable sites, AUC of s_B alone (baseline b), and the share of
      new / stable sites the rule "solar in B, not in A" flags;
  T3  estimated build year (first year after which the site stays above the line) vs USPVDB's operating year.
Writes <run dir>/first.json and prints the tables.
"""

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.stats import rankdata

from multiyear_ne.layers import NE, YEARS
from multiyear_ne.truth import footprints

WINDOWS = {"T2a": (2017, 2025, None), "T2b": (2018, 2023, None), "T2c": (2020, 2025, "ME")}
Y0 = YEARS[0]


def auc(pos: np.ndarray, neg: np.ndarray) -> float | None:
    if not len(pos) or not len(neg):
        return None
    r = rankdata(np.concatenate([pos, neg]))
    return float((r[: len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def load_scores(run_dir: Path) -> tuple[np.ndarray, np.ndarray]:
    ids, sc = [], []
    for region in NE:
        ids.append(np.load(run_dir / "scores" / f"{region}.ids.npy"))
        sc.append(np.load(run_dir / "scores" / f"{region}.scores.npy", mmap_mode="r"))
    all_ids = np.concatenate(ids)
    order = np.argsort(all_ids)
    return all_ids[order], np.concatenate(sc, axis=1)[:, order]


def f(x: float | None) -> str:
    return "—" if x is None else f"{x:.2f}"


def build_year(traj: np.ndarray, line: np.ndarray) -> int | None:
    """First year after which the site stays at or above the line; None if it is below in the last year."""
    above = traj >= line
    if not above[-1]:
        return None
    below = np.flatnonzero(~above)
    return Y0 + (int(below[-1]) + 1 if len(below) else 0)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("run_dir", type=Path)
    p.add_argument("--pct", type=float, default=10.0)
    args = p.parse_args()
    meta = json.loads((args.run_dir / "seeds.json").read_text())
    line = np.array(
        [
            np.percentile([m for m in meta["calibration"][str(y)]["seed_mean"] if m is not None], args.pct)
            for y in YEARS
        ],
        dtype=np.float32,
    )
    ids, scores = load_scores(args.run_dir)

    g = footprints("uspvdb")
    traj, found = [], []
    for cells in g["cells"]:
        i = np.minimum(np.searchsorted(ids, cells), len(ids) - 1)
        i = i[ids[i] == cells]
        found.append(len(i))
        traj.append(scores[:, i].mean(axis=1) if len(i) else np.full(len(YEARS), np.nan))
    g["n_found"] = found
    t = np.array(traj)  # [sites, years]
    ok = g["n_found"].to_numpy() > 0
    yr = g["year"].to_numpy()

    rng = np.random.default_rng(0)
    bg = scores[:, rng.choice(scores.shape[1], size=min(2_000_000, scores.shape[1]), replace=False)]
    n_cells = scores.shape[1]

    res: dict = {
        "run": meta["run_id"],
        "pct": args.pct,
        "line": line.tolist(),
        "sites": int(ok.sum()),
        "T1": [],
        "T2": {},
    }
    for k, y in enumerate(YEARS):
        on, later = ok & (yr < y), ok & (yr > y)
        bg_share = float((bg[k] >= line[k]).mean())
        res["T1"].append(
            {
                "year": y,
                "operating": int(on.sum()),
                "operating_above": float((t[on, k] >= line[k]).mean()) if on.any() else None,
                "not_yet": int(later.sum()),
                "not_yet_above": float((t[later, k] >= line[k]).mean()) if later.any() else None,
                "background_share": bg_share,
                "background_cells": round(bg_share * n_cells),
            }
        )
    for name, (a, b, state) in WINDOWS.items():
        sel = ok & (g["state"].to_numpy() == state) if state else ok
        new, stable = sel & (yr > a) & (yr < b), sel & (yr < a)
        ia, ib = a - Y0, b - Y0
        d = t[:, ib] - t[:, ia]
        flag = (t[:, ib] >= line[ib]) & (t[:, ia] < line[ia])
        res["T2"][name] = {
            "A": a,
            "B": b,
            "new": int(new.sum()),
            "stable": int(stable.sum()),
            "auc_delta": auc(d[new], d[stable]),
            "auc_sB_only": auc(t[new, ib], t[stable, ib]),
            "flagged_new": float(flag[new].mean()) if new.any() else None,
            "flagged_stable": float(flag[stable].mean()) if stable.any() else None,
        }
    est = np.array([build_year(t[i], line) if ok[i] else None for i in range(len(g))], dtype=object)
    dated = ok & (yr >= 2018) & (yr <= 2024)
    diffs = np.array([est[i] - yr[i] for i in np.flatnonzero(dated) if est[i] is not None])
    old = ok & (yr < 2017)
    res["T3"] = {
        "dated_sites": int(dated.sum()),
        "estimated": len(diffs),
        "within_1y": float((np.abs(diffs) <= 1).mean()) if len(diffs) else None,
        "diff_hist": {int(k): int(v) for k, v in zip(*np.unique(diffs, return_counts=True), strict=True)},
        "old_sites_always_on": float(np.mean([est[i] == Y0 for i in np.flatnonzero(old)])) if old.any() else None,
    }
    (args.run_dir / f"first-p{args.pct:g}.json").write_text(json.dumps(res, indent=1))

    print(f"run {meta['run_id']}, line = p{args.pct:g} of the seeds' mean score; {res['sites']} sites with cells\n")
    print("| year | line | operating above | not yet built above | background cells above |\n|---|---|---|---|---|")
    for r, lv in zip(res["T1"], line, strict=True):
        print(
            f"| {r['year']} | {lv:.3f} | {f(r['operating_above'])} of {r['operating']} | "
            f"{f(r['not_yet_above'])} of {r['not_yet']} | {r['background_cells']:,} ({r['background_share']:.2%}) |"
        )
    print("\n| window | new / stable | AUC Δ | AUC s_B only | rule flags new | rule flags stable |")
    print("|---|---|---|---|---|---|")
    for name, r in res["T2"].items():
        print(
            f"| {name} {r['A']}→{r['B']} | {r['new']} / {r['stable']} | {f(r['auc_delta'])} | {f(r['auc_sB_only'])} "
            f"| {f(r['flagged_new'])} | {f(r['flagged_stable'])} |"
        )
    t3 = res["T3"]
    print(f"\nT3: {t3['estimated']} of {t3['dated_sites']} sites (2018-2024) get a year; within ±1: {t3['within_1y']}")
    print(f"    estimated - USPVDB year: {t3['diff_hist']}; pre-2017 sites 'always on': {t3['old_sites_always_on']}")


if __name__ == "__main__":
    main()
