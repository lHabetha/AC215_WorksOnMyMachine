"""Change queries scored per 40 m cell against dated truth, on full and on keyframe layers (plan §4.1, §6.6, §6.7):
T4 "areas that became deforested since 2020", T5 "areas that became developed since 2017", T6 "farmland lost to
development since 2022".

    uv run python -m multiyear_ne.change [--taus 0.95 0.97]

Needs the seeds and per-cell truth of multiyear_ne.forest (seeds, truth) and multiyear_ne.nlcd (truth, seeds for
developed and farmland), all in $EG_WORK. Seeds are held out in NY/NJ/PA. Per concept c, q_c = unit mean over seeds
of each seed's unit mean cell vector in 2025 (year B of every task, so the query comes from the year it is checked
in), and line_c(Y) = 10th percentile of the seeds' own mean scores in year Y (the "is c" line of plan §4 step 3).

Methods, with s_c(Y) = q_c . v_Y and the task's years A < B:
  generic        1 - cos(v_A, v_B)                     baseline (a): change of any kind
  static         s_c(B) for a gain, s_c(A) for a loss  baseline (b): the concept in one year, ignoring change
  delta          s_c(B) - s_c(A) for a gain, s_c(A) - s_c(B) for a loss
  delta_gated    delta where the cell is c in B (gain) or in A (loss) by line_c, else -9
  generic_gated  1 - cos, gated the same way
T6 is a gain of developed on farmland, so it also has
  prior          delta of developed where the cell is farmland in A (s_farmland(A) >= line), else -9
  prior_gated    prior, and developed in B
  both           delta of developed + (s_farmland(A) - s_farmland(B)), where farmland in A
Keyframe at tau: v_A is replaced by v_2025 wherever cos(v_A, v_2025) >= tau (B = 2025 is the keyframe itself).

Metrics, per cell over all 107.3 M New England cells: AUC of positives against each negative set (at most 2 M of
each, sampled); precision@k = share of positives among the k top-scored cells (k = 1,000, 10,000, 100,000); R@P =
share of positives among the top |P| cells (P = all positives). The base rate is |P| / all cells. Writes
$EG_WORK/change-<run_id>.json and .md.
"""

import argparse
import json
import time

import geopandas as gpd
import numpy as np

from earthgrep.aef import decode
from earthgrep.runlog import get_logger, run
from multiyear_ne import forest, nlcd
from multiyear_ne.first import auc
from multiyear_ne.keyframe import ranked
from multiyear_ne.layers import NE, WORK, Shard

log = get_logger("multiyear-ne")
YS = (2017, 2020, 2022, 2025)  # every year a task needs; the last is B for all of them and the keyframe
CONCEPTS = ("forest", "developed", "farmland")
TASKS = {
    "T4": {"a": 2020, "b": 2025, "concept": "forest", "loss": True},
    "T5": {"a": 2017, "b": 2025, "concept": "developed", "loss": False},
    "T6": {"a": 2022, "b": 2025, "concept": "developed", "loss": False, "prior": "farmland"},
}
NEGATIVES = {"T4": ("stable_forest",), "T5": ("stable", "never"), "T6": ("stable_farm", "stable")}
KS = (1_000, 10_000, 100_000)
SAMPLE = 2_000_000
CHUNK = 1 << 22
OFF = -9.0  # score of a cell a gate removes


def seed_file(concept: str, draw: int) -> str:
    if concept == "forest":
        return str(forest.OUT / f"seeds-draw{draw}.parquet")
    return str(nlcd.OUT / f"seeds-{concept}-draw{draw}.parquet")


def seed_vectors(seeds: gpd.GeoDataFrame, year: int) -> list[np.ndarray]:
    """Decoded vectors of each seed's cells in one year (empty where the index holds none)."""
    cells = [np.asarray(c, np.uint64) for c in seeds["cells"]]
    out: list[np.ndarray] = [np.empty((0, 64), np.float32)] * len(seeds)
    for region in sorted(set(seeds["region"])):
        mine = [i for i, r in enumerate(seeds["region"]) if r == region]
        ids, vecs = Shard(year, region).gather(np.concatenate([cells[i] for i in mine]))
        dec = decode(vecs)
        for i in mine:
            out[i] = dec[np.isin(ids, cells[i])]
    return out


def queries(draw: int) -> tuple[np.ndarray, dict, dict]:
    """(q [3, 64] in CONCEPTS order, lines[concept][year], seed counts)."""
    qs, lines, counts = [], {}, {}
    for c in CONCEPTS:
        seeds = gpd.read_parquet(seed_file(c, draw))
        sv = {y: seed_vectors(seeds, y) for y in YS}
        means = [v.mean(axis=0) for v in sv[YS[-1]] if len(v)]
        q = np.mean([m / np.linalg.norm(m) for m in means], axis=0)
        q /= np.linalg.norm(q)
        qs.append(q)
        lines[c] = {y: float(np.percentile([(v @ q).mean() for v in sv[y] if len(v)], 10)) for y in YS}
        counts[c] = {"seeds": len(seeds), "used": len(means), "by_region": seeds["region"].value_counts().to_dict()}
        log.info("query", extra={"concept": c, **counts[c], "lines": lines[c]})
    return np.asarray(qs, np.float32), lines, counts


def region_arrays(region: str, q: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(ids sorted, scores [len(YS), 3, n], cos(v_Y, v_2025) [len(YS) - 1, n]) of one region."""
    ids, key = Shard(YS[-1], region).sorted()
    n = len(ids)
    s = np.empty((len(YS), len(q), n), np.float32)
    cos = np.empty((len(YS) - 1, n), np.float32)
    for i in range(0, n, CHUNK):
        s[-1, :, i : i + CHUNK] = (decode(key[i : i + CHUNK]) @ q.T).T
    for j, year in enumerate(YS[:-1]):
        y_ids, vecs = Shard(year, region).sorted()
        if not np.array_equal(y_ids, ids):
            raise SystemExit(f"{region} {year}: cell ids differ from {YS[-1]}; run multiyear_ne.check")
        for i in range(0, n, CHUNK):
            dv, dk = decode(vecs[i : i + CHUNK]), decode(key[i : i + CHUNK])
            s[j, :, i : i + CHUNK] = (dv @ q.T).T
            cos[j, i : i + CHUNK] = np.einsum("ij,ij->i", dv, dk)
        del vecs
    return ids, s, cos


def labels(region: str, ids: np.ndarray) -> dict[str, np.ndarray]:
    """Per task, int8 per cell: 1 positive, 2.. the task's NEGATIVES in order, 0 don't-care."""
    f = np.load(forest.OUT / f"{region}.npz")
    n_ = np.load(nlcd.OUT / f"{region}.npz")
    for name, d in (("forest", f), ("nlcd", n_)):
        if not np.array_equal(d["ids"], ids):
            raise SystemExit(f"{region}: {name} truth ids differ from the index; rerun its truth step")
    ft = {k: f[k] for k in ("loss_n", "lossyear", "tc2000")}
    t = nlcd.tasks(n_["cls"])
    sets = {
        "T4": (forest.lost(ft, 2020, 2025), forest.stable(ft)),
        "T5": (t["t5_new"], t["t5_stable"], t["t5_never"]),
        "T6": (t["t6_new"], t["t6_stable_farm"], t["t6_stable"]),
    }
    out = {}
    for task, masks in sets.items():
        lab = np.zeros(len(ids), np.int8)
        for code, m in reversed(list(enumerate(masks, start=1))):  # positives win over negatives
            lab[m] = code
        out[task] = lab
    return out


def methods(task: str, s: np.ndarray, cos: np.ndarray, lines: dict, tau: float | None) -> dict[str, np.ndarray]:
    """Change score per cell for every method of the task (higher = more likely the change asked for)."""
    t = TASKS[task]
    ia, ib = YS.index(t["a"]), YS.index(t["b"])
    stored = None if tau is None else cos[ia] < tau

    def at(k: int, year_i: int) -> np.ndarray:
        x = s[year_i, k]
        return x if stored is None or year_i == len(YS) - 1 else np.where(stored, x, s[-1, k])

    c = CONCEPTS.index(t["concept"])
    a_c, b_c = at(c, ia), at(c, ib)
    generic = 1 - cos[ia] if stored is None else np.where(stored, 1 - cos[ia], 0).astype(np.float32)
    if t["loss"]:
        static, delta, gate = a_c, a_c - b_c, a_c >= lines[t["concept"]][t["a"]]
    else:
        static, delta, gate = b_c, b_c - a_c, b_c >= lines[t["concept"]][t["b"]]
    out = {
        "generic": generic,
        "static": static,
        "delta": delta,
        "delta_gated": np.where(gate, delta, OFF),
        "generic_gated": np.where(gate, generic, OFF),
    }
    if "prior" in t:
        p = CONCEPTS.index(t["prior"])
        a_p, b_p = at(p, ia), at(p, ib)
        prior = a_p >= lines[t["prior"]][t["a"]]
        out["prior"] = np.where(prior, delta, OFF)
        out["prior_gated"] = np.where(prior & gate, delta, OFF)
        out["both"] = np.where(prior, delta + (a_p - b_p), OFF)
    return {k: v.astype(np.float32, copy=False) for k, v in out.items()}


def metrics(score: np.ndarray, lab: np.ndarray, negatives: tuple[str, ...], rng: np.random.Generator) -> dict:
    pos = lab == 1
    n_pos = int(pos.sum())
    top = ranked(score, max(*KS, n_pos))
    hit = pos[top]

    def sample(m: np.ndarray) -> np.ndarray:
        i = np.flatnonzero(m)
        return score[rng.choice(i, size=min(SAMPLE, len(i)), replace=False)]

    sp = sample(pos)
    return {
        "auc": {name: auc(sp, sample(lab == code)) for code, name in enumerate(negatives, start=2)},
        "precision": {str(k): float(hit[:k].mean()) for k in KS},
        "recall_at_p": float(hit[:n_pos].mean()),
    }


def table(res: dict) -> str:
    modes = ["full", *(str(t) for t in res["taus"])]
    lines = [f"# Change queries per cell, run {res['run_id']}", ""]
    for task, r in res["tasks"].items():
        t = TASKS[task]
        lines += [
            f"## {task}: {r['question']} (A = {t['a']}, B = {t['b']})",
            "",
            f"{r['positives']:,} positive cells, base rate {100 * r['base_rate']:.2f} %; negatives "
            + ", ".join(f"{k} {v:,}" for k, v in r["negatives"].items())
            + f". Cells shown: AUC vs {NEGATIVES[task][0]} · precision@10,000 · R@P.",
            "",
            "| method | " + " | ".join("full" if m == "full" else f"keyframe {m}" for m in modes) + " |",
            "|---|" + "---|" * len(modes),
        ]
        for name in r["full"]:
            cells = []
            for m in modes:
                x = r[m][name]
                a = x["auc"][NEGATIVES[task][0]]
                cells.append(f"{a:.3f} · {100 * x['precision']['10000']:.1f} % · {100 * x['recall_at_p']:.1f} %")
            lines.append(f"| {name} | " + " | ".join(cells) + " |")
        lines.append("")
    return "\n".join(lines)


QUESTIONS = {
    "T4": "areas that became deforested since 2020",
    "T5": "areas that became developed since 2017",
    "T6": "farmland lost to development since 2022",
}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--taus", type=float, nargs="*", default=[0.95, 0.97])
    p.add_argument("--draw", type=int, default=0)
    p.add_argument("--seed", type=int, default=0)
    args = p.parse_args()
    rng = np.random.default_rng(args.seed)
    with run() as run_id:
        q, lines, counts = queries(args.draw)
        parts: dict[str, list] = {"s": [], "cos": [], **{t: [] for t in TASKS}}
        for region in NE:
            t0 = time.time()
            ids, s, cos = region_arrays(region, q)
            parts["s"].append(s)
            parts["cos"].append(cos)
            for task, lab in labels(region, ids).items():
                parts[task].append(lab)
            log.info("region scored", extra={"region": region, "cells": len(ids), "s": round(time.time() - t0)})
        s, cos = np.concatenate(parts.pop("s"), axis=2), np.concatenate(parts.pop("cos"), axis=1)
        res: dict = {"run_id": run_id, "taus": args.taus, "draw": args.draw, "seeds": counts, "lines": lines}
        res["tasks"] = {}
        for task in TASKS:
            lab = np.concatenate(parts[task])
            r = {
                "question": QUESTIONS[task],
                "positives": int((lab == 1).sum()),
                "base_rate": float((lab == 1).mean()),
                "negatives": {n: int((lab == c).sum()) for c, n in enumerate(NEGATIVES[task], start=2)},
            }
            for tau in [None, *args.taus]:
                mode = "full" if tau is None else str(tau)
                r[mode] = {}
                for name, score in methods(task, s, cos, lines, tau).items():
                    r[mode][name] = metrics(score, lab, NEGATIVES[task], rng)
                if tau is not None:
                    r[mode]["_stored_share_A"] = float((cos[YS.index(TASKS[task]["a"])] < tau).mean())
                log.info("task scored", extra={"task": task, "mode": mode})
            res["tasks"][task] = r
        for task in res["tasks"].values():  # keep the method table free of the bookkeeping entry
            for m in ["full", *(str(t) for t in args.taus)]:
                task.setdefault("stored_share_A", {})[m] = task[m].pop("_stored_share_A", 1.0)
        path = WORK / f"change-{run_id}.json"
        path.write_text(json.dumps(res, indent=1))
        path.with_suffix(".md").write_text(table(res))
        print(path)


if __name__ == "__main__":
    main()
