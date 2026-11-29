"""Score detector outputs against the labels (`eval/LABELING.md` + `weight` + `split`), with 90 % bootstrap intervals.

    python evaluate.py tune  <labels.jsonl> <frozen.json> A=out/a.jsonl B=out/b.jsonl ...   # dev only: thresholds
    python evaluate.py test  <labels.jsonl> <frozen.json> <results.json> A=... B=...        # test, once, frozen
    python evaluate.py devreport ...                                         # the same report on dev
    python evaluate.py md   <results.json> <results.md>

Definitions (all weighted with the label `weight`, so they estimate the 4,000-parcel random frame):
- A view is a positive when its verdict is `change` (at least one `sure` entry). `unclear` views are left out of the
  precision/recall numbers and counted separately. A view's score = its highest candidate score.
- Per kind: a view is positive for a kind when it has a sure entry of that kind; its score for the kind = the highest
  candidate of that kind. Kinds a method never outputs are reported as "not attempted".
- "No change right" = of the views the method calls unchanged (score below its threshold), the share labelled `none`.
- Located recall: share of sure entries that a candidate at or above the threshold touches (polygons, 2 m tolerance).
- Size error: for a sure entry of a measured kind and the best overlapping candidate of a compatible kind, the
  candidate's area against the area of the labelled outline (median absolute relative error, median ratio).
- Prefilter:
  recall of change views among the top 5 / 10 / 20 / 30 / 50 / 70 % of views by score (the share is weighted).
- Thresholds are chosen on dev (best weighted F1 for "any change" and for each kind) and frozen before test.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from shapely.geometry import Polygon
from shapely.validation import make_valid

from common import KINDS, VIEWS, load_views, read_jsonl

B = 1000
RNG = np.random.default_rng(215)
SIZE_OK = {  # candidate kinds whose area may be compared with a labelled kind
    "new_building": {"new_building", "outbuilding", "addition"},
    "addition": {"addition", "new_building", "outbuilding"},
    "outbuilding": {"outbuilding", "new_building", "addition"},
    "demolition": {"demolition"},
    "pool": {"pool"},
    "deck": {"deck", "paving"},
    "paving": {"paving", "deck"},
}


GROUPS = {
    "building": {"new_building", "addition", "outbuilding"},
    "pool": {"pool"},
    "deck": {"deck"},
    "deck or paving": {"deck", "paving"},
    "solar": {"solar"},
}


def poly(pts: list[list[float]]) -> Polygon | None:
    if not pts or len(pts) < 3:
        return None
    p = Polygon(pts)
    return p if p.is_valid else make_valid(p).buffer(0)


def load(labels: str, outs: dict[str, str]) -> tuple[list[dict], dict[str, dict[str, dict]], dict[str, float]]:
    lab = read_jsonl(Path(labels))
    mpk = {v.key: v.m_per_px * v.extra.get("px", 800) / 1000 for v in load_views(VIEWS)}  # metres per 0..1000 unit
    res = {}
    for name, path in outs.items():
        res[name] = {f"{r['parcel_id']}_{r['view']}": r for r in read_jsonl(Path(path))}
    return lab, res, mpk


def view_scores(rows: list[dict], out: dict[str, dict], kind: str | None) -> np.ndarray:
    s = np.zeros(len(rows))
    for i, r in enumerate(rows):
        cs = out.get(f"{r['parcel_id']}_{r['view']}", {}).get("candidates", [])
        cs = [c["score"] for c in cs if kind is None or c["kind"] == kind]
        s[i] = max(cs) if cs else 0.0
    return s


def truth(rows: list[dict], kind: str | None) -> np.ndarray:
    if kind is None:
        return np.array([r["verdict"] == "change" for r in rows])
    return np.array([any(c.get("sure") and c["kind"] == kind for c in r.get("changes", [])) for r in rows])


def ranked(y: np.ndarray, s: np.ndarray, w: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Cumulative (positive weight, total weight) down the ranking. Equal scores form ONE step (no lucky file order)."""
    _, g = np.unique(-s, return_inverse=True)
    return np.cumsum(np.bincount(g, w * y)), np.cumsum(np.bincount(g, w))


def wap(y: np.ndarray, s: np.ndarray, w: np.ndarray) -> float:
    """Weighted average precision; views with equal scores count as one step."""
    if w[y].sum() == 0:
        return float("nan")
    tp, tot = ranked(y, s, w)
    return float((tp / tot * np.diff(tp, prepend=0.0)).sum() / tp[-1])


def prf(y: np.ndarray, s: np.ndarray, w: np.ndarray, thr: float) -> dict[str, float]:
    p = s >= thr
    tp, fp, fn, tn = (w * (p & y)).sum(), (w * (p & ~y)).sum(), (w * (~p & y)).sum(), (w * (~p & ~y)).sum()
    nan = float("nan")
    return {
        "precision": tp / (tp + fp) if tp + fp else nan,
        "recall": tp / (tp + fn) if tp + fn else nan,
        "f1": 2 * tp / (2 * tp + fp + fn) if tp else 0.0,
        "none_right": tn / (tn + fn) if tn + fn else nan,
        "specificity": tn / (tn + fp) if tn + fp else nan,
        "flagged_share": (tp + fp) / w.sum(),
    }


def best_thr(y: np.ndarray, s: np.ndarray, w: np.ndarray) -> float:
    cand = np.unique(s[s > 0])
    if not len(cand) or not y.any():
        return 1.01
    f1 = [prf(y, s, w, t)["f1"] for t in cand]
    return float(cand[int(np.argmax(f1))])


def keep_recall(y: np.ndarray, s: np.ndarray, w: np.ndarray, share: float) -> float:
    """Recall when the top `share` (by weight) is kept; a group of equal scores is kept in part, at random."""
    tp, tot = ranked(y, s, w)
    if tp[-1] == 0:
        return float("nan")
    return float(np.interp(share * tot[-1], np.append(0.0, tot), np.append(0.0, tp)) / tp[-1])


def located(rows: list[dict], out: dict[str, dict], thr: float, mpk: dict[str, float]) -> tuple[np.ndarray, np.ndarray]:
    """Per sure entry: (found by a candidate >= thr within 2 m, weight)."""
    hit, wt = [], []
    for r in rows:
        key = f"{r['parcel_id']}_{r['view']}"
        cs = [poly(c["poly"]) for c in out.get(key, {}).get("candidates", []) if c["score"] >= thr]
        tol = 2.0 / mpk.get(key, 0.12)
        for e in r.get("changes", []):
            if not e.get("sure"):
                continue
            g = poly(e.get("where", []))
            hit.append(bool(g is not None and any(c is not None and c.intersects(g.buffer(tol)) for c in cs)))
            wt.append(r.get("weight", 1.0))
    return np.array(hit, bool), np.array(wt, float)


def sizes(rows: list[dict], out: dict[str, dict], mpk: dict[str, float]) -> tuple[np.ndarray, np.ndarray]:
    """(candidate area / labelled area, weight) for sure entries of measured kinds with an overlapping candidate."""
    ratio, wt = [], []
    for r in rows:
        key = f"{r['parcel_id']}_{r['view']}"
        k2 = mpk.get(key, 0.12) ** 2
        cs = out.get(key, {}).get("candidates", [])
        for e in r.get("changes", []):
            ok = SIZE_OK.get(e["kind"])
            g = poly(e.get("where", []))
            if not (e.get("sure") and ok and g is not None and g.area > 0):
                continue
            best, bi = None, 0.0
            for c in cs:
                p = poly(c["poly"])
                if c["kind"] in ok and p is not None and "area_m2" in c:
                    i = p.intersection(g).area
                    if i > bi:
                        best, bi = c, i
            if best is not None:
                ratio.append(best["area_m2"] / (g.area * k2))
                wt.append(r.get("weight", 1.0))
    return np.array(ratio), np.array(wt)


def boot(fn: Callable[[np.ndarray], float], n: int) -> list[float | None]:
    """90 % percentile interval of fn over view resamples (fn gets an index array)."""
    vals = [fn(RNG.integers(0, n, n)) for _ in range(B)]
    vals = [v for v in vals if v == v]
    return [round(float(np.percentile(vals, 5)), 4), round(float(np.percentile(vals, 95)), 4)] if vals else [None, None]


def r4(x: float) -> float | None:
    return None if x != x else round(float(x), 4)


def kinds_of(out: dict[str, dict]) -> set[str]:
    return {c["kind"] for r in out.values() for c in r.get("candidates", [])}


def tune(labels: str, frozen: str, outs: dict[str, str]) -> None:
    lab, res, _ = load(labels, outs)
    dev = [r for r in lab if r.get("split") == "dev" and r["verdict"] != "unclear"]
    w = np.array([r.get("weight", 1.0) for r in dev])
    fr: dict[str, Any] = {"n_dev": len(dev)}
    for name, out in res.items():
        t = {"any": best_thr(truth(dev, None), view_scores(dev, out, None), w)}
        for k in kinds_of(out) & set(KINDS):
            t[k] = best_thr(truth(dev, k), view_scores(dev, out, k), w)
        fr[name] = t
    Path(frozen).write_text(json.dumps(fr, indent=1))
    print(json.dumps(fr, indent=1))


def report(labels: str, frozen: str, result: str, outs: dict[str, str], split: str = "test") -> None:
    lab, res, mpk = load(labels, outs)
    fr = json.loads(Path(frozen).read_text())
    allv = [r for r in lab if r.get("split") == split]
    rows = [r for r in allv if r["verdict"] != "unclear"]
    w = np.array([r.get("weight", 1.0) for r in rows])
    n = len(rows)
    rep: dict[str, Any] = {
        "split": split,
        "views": len(allv),
        "unclear": len(allv) - n,
        "positives": int(truth(rows, None).sum()),
        "methods": {},
    }
    for name, out in res.items():
        m: dict[str, Any] = {}
        y, s, thr = truth(rows, None), view_scores(rows, out, None), fr[name]["any"]
        a = prf(y, s, w, thr)
        m["any"] = {k: r4(v) for k, v in a.items()} | {"threshold": thr, "ap": r4(wap(y, s, w))}
        for k in ("precision", "recall", "none_right"):
            m["any"][f"{k}_ci"] = boot(lambda i, k=k, y=y, s=s, thr=thr: prf(y[i], s[i], w[i], thr)[k], n)
        m["any"]["ap_ci"] = boot(lambda i, y=y, s=s: wap(y[i], s[i], w[i]), n)
        m["prefilter"] = {}
        for sh in (0.05, 0.1, 0.2, 0.3, 0.5, 0.7):
            m["prefilter"][f"keep_{int(sh * 100)}"] = {
                "recall": r4(keep_recall(y, s, w, sh)),
                "ci": boot(lambda i, sh=sh, y=y, s=s: keep_recall(y[i], s[i], w[i], sh), n),
            }
        hit, hw = located(rows, out, thr, mpk)
        m["located_recall"] = r4((hit * hw).sum() / hw.sum()) if len(hw) else None
        m["kinds"] = {}
        attempted = kinds_of(out)
        for k in KINDS:
            yk = truth(rows, k)
            if k not in attempted:
                m["kinds"][k] = {"attempted": False, "positives": int(yk.sum())}
                continue
            sk, tk = view_scores(rows, out, k), fr[name].get(k, 1.01)
            q = prf(yk, sk, w, tk)
            m["kinds"][k] = {
                "attempted": True,
                "positives": int(yk.sum()),
                "threshold": tk,
                "precision": r4(q["precision"]),
                "recall": r4(q["recall"]),
                "ap": r4(wap(yk, sk, w)),
                "precision_ci": boot(lambda i, yk=yk, sk=sk, tk=tk: prf(yk[i], sk[i], w[i], tk)["precision"], n),
                "recall_ci": boot(lambda i, yk=yk, sk=sk, tk=tk: prf(yk[i], sk[i], w[i], tk)["recall"], n),
            }
        m["groups"] = {}
        for g, ks in GROUPS.items():  # the right place with a neighbouring kind (shed or addition) counts here
            if not ks & attempted:
                continue
            yg = np.any([truth(rows, k) for k in sorted(ks)], axis=0)
            sg = np.max([view_scores(rows, out, k) for k in sorted(ks)], axis=0)
            m["groups"][g] = {
                "positives": int(yg.sum()),
                "ap": r4(wap(yg, sg, w)),
                "ap_ci": boot(lambda i, yg=yg, sg=sg: wap(yg[i], sg[i], w[i]), n),
            }
        ratio, rw = sizes(rows, out, mpk)
        if len(ratio):
            err = np.abs(ratio - 1)
            m["size"] = {
                "n": len(ratio),
                "median_abs_rel_error": r4(wmedian(err, rw)),
                "median_ratio": r4(wmedian(ratio, rw)),
                "median_abs_rel_error_ci": boot(lambda i, err=err, rw=rw: wmedian(err[i], rw[i]), len(ratio)),
            }
        rep["methods"][name] = m
    Path(result).write_text(json.dumps(rep, indent=1))
    print(json.dumps({k: v["any"] for k, v in rep["methods"].items()}, indent=1))


def wmedian(x: np.ndarray, w: np.ndarray) -> float:
    if not len(x):
        return float("nan")
    o = np.argsort(x)
    c = np.cumsum(w[o])
    return float(x[o][np.searchsorted(c, c[-1] / 2)])


def pct(x: float | None) -> str:
    return "-" if x is None else f"{100 * x:.0f}"


def ci(x: float | None, c: list[float | None]) -> str:
    return pct(x) if x is None or c[0] is None else f"{pct(x)} ({pct(c[0])} to {pct(c[1])})"


def markdown(result: str, out: str) -> None:
    """Results JSON -> Markdown tables. All numbers in percent, with 90 % intervals."""
    rep = json.loads(Path(result).read_text())
    ms = rep["methods"]
    t = [
        f"Split `{rep['split']}`: {rep['views']} views, {rep['unclear']} unclear (left out), {rep['positives']} with a "
        "change. Weighted to the 4,000-parcel random frame. Percent, with 90 % bootstrap intervals.",
        "",
        "## Any change",
        "",
        "| Method | Average precision | Precision | Recall | 'No change' right | Flagged | Located recall |",
        "|---|---|---|---|---|---|---|",
    ]
    for n, m in ms.items():
        a = m["any"]
        t.append(
            f"| {n} | {ci(a['ap'], a['ap_ci'])} | {ci(a['precision'], a['precision_ci'])} | "
            f"{ci(a['recall'], a['recall_ci'])} | {ci(a['none_right'], a['none_right_ci'])} | "
            f"{pct(a['flagged_share'])} | {pct(m['located_recall'])} |"
        )
    t += [
        "",
        "## Prefilter: recall of changed views when this share of views is kept",
        "",
        "| Method | 5 % | 10 % | 20 % | 30 % | 50 % | 70 % |",
        "|---|---|---|---|---|---|---|",
    ]
    for n, m in ms.items():
        t.append(f"| {n} | " + " | ".join(ci(x["recall"], x["ci"]) for x in m["prefilter"].values()) + " |")
    t += [
        "",
        "## Per kind: precision / recall / average precision (number of positive views)",
        "",
        "| Method | " + " | ".join(KINDS) + " |",
        "|---" * (len(KINDS) + 1) + "|",
    ]
    for n, m in ms.items():
        cells = []
        for k in KINDS:
            q = m["kinds"][k]
            cells.append(
                f"{pct(q['precision'])} / {pct(q['recall'])} / {pct(q['ap'])} ({q['positives']})"
                if q["attempted"]
                else f"not attempted ({q['positives']})"
            )
        t.append(f"| {n} | " + " | ".join(cells) + " |")
    t += ["", "## Average precision by group (view level)", "", "| Method | " + " | ".join(GROUPS) + " |"]
    t.append("|---" * (len(GROUPS) + 1) + "|")
    for n, m in ms.items():
        cells = [m["groups"].get(g) for g in GROUPS]
        t.append(f"| {n} | " + " | ".join(ci(q["ap"], q["ap_ci"]) if q else "not attempted" for q in cells) + " |")
    t += [
        "",
        "## Size of a located change (detector area against the labelled outline)",
        "",
        "| Method | Sizes compared | Median error | Median ratio |",
        "|---|---|---|---|",
    ]
    for n, m in ms.items():
        if "size" in m:
            z = m["size"]
            t.append(
                f"| {n} | {z['n']} | {ci(z['median_abs_rel_error'], z['median_abs_rel_error_ci'])} | "
                f"{z['median_ratio']:.2f} |"
            )
    Path(out).write_text("\n".join(t) + "\n")


def main() -> None:
    if sys.argv[1] == "md":
        return markdown(sys.argv[2], sys.argv[3])
    mode, labels, frozen, *rest = sys.argv[1:]
    if mode == "tune":
        tune(labels, frozen, dict(a.split("=", 1) for a in rest))
    else:
        result, *rest = rest
        report(labels, frozen, result, dict(a.split("=", 1) for a in rest), "dev" if mode == "devreport" else "test")


if __name__ == "__main__":
    main()
