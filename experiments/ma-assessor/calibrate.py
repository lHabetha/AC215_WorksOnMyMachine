"""Turn the close-up check's answers into honest probabilities, with the labelled DEV half only.

    python calibrate.py <labels.jsonl> <out.json> <verify file> [<second verify file>]

One row per candidate. It is right (1) when a SURE label of the same group lies within 2.5 m of its outline (or of the
middle of its close-up when it has no outline), wrong (0) when not, and left out when only an unsure label is there or
the view is unclear. A logistic regression on a few numbers, weighted so that the rates are Barnstable's, gives the
probability. Its quality is reported from 10-fold cross-validation grouped by property (never from the rows it saw).
"""

import json
import sys
from collections import defaultdict

import numpy as np
from eval.score import GROUP
from shapely.geometry import Point, Polygon
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GroupKFold

NAMES = ["bias", "cert", "real", "first", "cert2", "real2", "small", "outside"]


def ground(ans: dict, bounds: list[float]) -> Polygon | None:
    """The answer's outline in EPSG:6348 metres."""
    pts = ans.get("outline") or []
    if len(pts) < 3 or any(len(p) != 2 for p in pts):
        return None
    l, b, r, t = bounds
    p = Polygon([(l + x / 1000 * (r - l), t - y / 1000 * (t - b)) for x, y in pts])
    p = p if p.is_valid else p.buffer(0)
    if p.geom_type == "MultiPolygon":
        p = max(p.geoms, key=lambda g: g.area)
    return p if p.geom_type == "Polygon" and p.area > 0.5 else None


def logit(c: float) -> float:
    c = min(max(c / 100, 0.02), 0.98)
    return float(np.log(c / (1 - c)))


def features(v: dict, v2: dict | None, inside: float | None = None) -> list[float]:
    a = v["answer"]
    b = v2["answer"] if v2 else None
    g = ground(a, v["bounds"])
    area = g.area * 10.7639 if g else 0.0
    return [
        1.0, logit(a["certainty"]), float(a["verdict"] == "real_change"), v["cand"]["first"] / 100,
        logit(b["certainty"]) if b else 0.0, float(b["verdict"] == "real_change") if b else 0.0,
        float(area < 100), float(inside is not None and inside < 0.5),
    ]  # fmt: skip


def probability(model: dict, x: list[float]) -> float:
    z = float(np.dot(model["coef"], x))
    return float(1 / (1 + np.exp(-z)))


def truth(labels: str, split: str) -> dict:
    out: dict = {}
    for line in open(labels):
        r = json.loads(line)
        if r["split"] != split:
            continue
        l, b, rr, t = r["bounds"]
        ch = []
        for c in r["changes"]:
            p = Polygon([(l + x / 1000 * (rr - l), t - y / 1000 * (t - b)) for x, y in c["where"]])
            ch.append({**c, "geom": p if p.is_valid else p.buffer(0)})
        out[(r["parcel_id"], r["view"])] = {"w": r["weight"], "verdict": r["verdict"], "changes": ch}
    return out


def judge(v: dict, t: dict) -> float | None:
    """1 right, 0 wrong, None cannot say."""
    g = ground(v["answer"], v["bounds"])
    l, b, r, top = v["bounds"]
    at = g if g is not None else Point((l + r) / 2, (b + top) / 2).buffer(2)
    k = GROUP.get(v["answer"]["kind"], v["answer"]["kind"])
    near = [c for c in t["changes"] if c["geom"].distance(at) <= 2.5]
    if any(c["sure"] and GROUP.get(c["kind"], c["kind"]) == k for c in near):
        return 1.0
    if any(not c["sure"] for c in near) or t["verdict"] == "unclear":
        return None
    return 0.0


def main(labels: str, out: str, first: str, second: str | None = None) -> None:
    t = truth(labels, "dev")
    vs = {r["id"]: r for r in map(json.loads, open(first))}
    v2 = {r["id"]: r for r in map(json.loads, open(second))} if second else {}
    X, y, w, g = [], [], [], []
    for i, v in vs.items():
        key = (v["cand"]["parcel_id"], v["cand"]["view"])
        if key not in t or (second and i not in v2):
            continue
        j = judge(v, t[key])
        if j is not None:
            X.append(features(v, v2.get(i)))
            y.append(j)
            w.append(t[key]["w"])
            g.append(key[0])
    X, y, w, g = np.array(X), np.array(y), np.array(w), np.array(g)
    keep = [k for k in range(X.shape[1]) if k == 0 or X[:, k].std() > 0]
    print(f"{len(y)} dev candidates, {int(y.sum())} right; weighted share right {np.average(y, weights=w):.3f}")
    fit = lambda a, b, c: LogisticRegression(C=0.5, fit_intercept=False, max_iter=2000).fit(a, b, sample_weight=c / c.mean())  # noqa: E731
    cv = np.zeros(len(y))
    for tr, te in GroupKFold(10).split(X, y, g):
        cv[te] = fit(X[tr][:, keep], y[tr], w[tr]).predict_proba(X[te][:, keep])[:, 1]
    bins = defaultdict(list)
    for p, yy, ww in zip(cv, y, w, strict=True):
        bins[min(int(p * 5), 4)].append((p, yy, ww))
    print("cross-validated: said -> was (weighted), n")
    for k in sorted(bins):
        b = np.array(bins[k])
        print(f"  {np.average(b[:, 0], weights=b[:, 2]):.2f} -> {np.average(b[:, 1], weights=b[:, 2]):.2f}  n={len(b)}")
    brier = np.average((cv - y) ** 2, weights=w)
    coef = np.zeros(X.shape[1])
    coef[keep] = fit(X[:, keep], y, w).coef_[0]
    with open(out, "w") as f:
        json.dump({"names": NAMES, "coef": coef.tolist(), "n": len(y), "right": int(y.sum()), "brier_cv": float(brier),
                   "two_checks": bool(second)}, f, indent=1)  # fmt: skip
    print("brier", round(float(brier), 4), dict(zip(NAMES, np.round(coef, 2), strict=True)))


if __name__ == "__main__":
    main(*sys.argv[1:])
