"""Calibrate one method, or fuse several, with a small logistic model on their candidates. Learns from `dev` only.

Every candidate of every method is one row. It is true when it overlaps a `sure` label of its view (at least 20 % of
the smaller polygon, the label grown by 1 m). Inputs: which method and kind, the method's score, the size, how much
lies inside the parcel, and the best score of each OTHER method's candidate at the same place. Rows carry the label
weight. The output candidate keeps its kind and area and gets the model's probability as its score.

Dev views get out-of-fold scores (5 folds by parcel), so that thresholds tuned on dev afterwards are not fooled by the
fit; all other views get the model fitted on all of dev. Test labels are never read here.

    python fuse.py <labels.jsonl> <out.jsonl> A=a.jsonl [B=b.jsonl ...]

Next to <out.jsonl> it saves <out>.model.json (the model fitted on all of dev), which `batch.py` applies.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

from common import KINDS, load_views, read_jsonl, write_jsonl
from evaluate import poly


def logit(p: float) -> float:
    p = min(max(p, 0.005), 0.995)
    return float(np.log(p / (1 - p)))


def overlap(p: Any, q: Any) -> float:
    if p is None or q is None or not p.intersects(q):
        return 0.0
    return p.intersection(q).area / max(min(p.area, q.area), 1e-6)


def rows_of(key: str, outs: dict[str, dict[str, dict]], names: list[str]) -> tuple[list[dict], np.ndarray, list[Any]]:
    cs = [(n, c, poly(c["poly"])) for n in names for c in outs[n].get(key, {}).get("candidates", [])[:12]]
    x = []
    for n, c, p in cs:
        f = [float(n == m) for m in names] + [logit(c["score"]) * (n == m) for m in names]
        f += [float(c["kind"] == k) for k in KINDS]
        f += [np.log1p(c.get("area_m2", 0.0)) / 3, float(c.get("inside", 1.0))]
        f += [float(c.get("old", 0.0)), float(c.get("p_to", 0.0)) - float(c.get("p_from", 0.0))]
        for m in names:  # support from the other methods at the same place
            f.append(max((d["score"] for k, d, q in cs if k == m and m != n and overlap(p, q) > 0.2), default=0.0))
        x.append(f)
    return [dict(c, src=n) for n, c, _ in cs], np.array(x, float), [p for _, _, p in cs]


def apply(cs: list[dict], x: np.ndarray, coef: np.ndarray, intercept: float) -> list[dict]:
    """The candidates with the model's probability as their score."""
    if cs:
        for c, z in zip(cs, x @ coef + intercept, strict=True):
            c["score"] = round(float(1 / (1 + np.exp(-z))), 5)
    return cs


def main(labels: str, out: str, specs: list[str]) -> None:
    from sklearn.linear_model import LogisticRegression

    outs = {
        n: {f"{r['parcel_id']}_{r['view']}": r for r in read_jsonl(Path(f))}
        for n, f in (s.split("=", 1) for s in specs)
    }
    names = list(outs)
    views = load_views()
    mpk = {v.key: v.m_per_px * v.extra.get("px", 800) / 1000 for v in views}
    dev = [r for r in read_jsonl(Path(labels)) if r.get("split") == "dev" and r["verdict"] != "unclear"]
    data: dict[str, tuple[list[dict], np.ndarray, np.ndarray, float]] = {}
    for r in dev:
        key = f"{r['parcel_id']}_{r['view']}"
        if key not in mpk:
            continue
        cs, x, ps = rows_of(key, outs, names)
        truth = [poly(e.get("where", [])) for e in r.get("changes", []) if e.get("sure")]
        truth = [t.buffer(1.0 / mpk[key]) for t in truth if t is not None]
        data[key] = (cs, x, np.array([any(overlap(p, t) > 0.2 for t in truth) for p in ps], bool), r.get("weight", 1.0))

    def fit(keys: list[str]) -> Any:
        use = [data[k] for k in keys if data[k][0]]
        x = np.concatenate([d[1] for d in use]) if use else np.zeros((0, 1))
        y = np.concatenate([d[2] for d in use]) if use else np.zeros(0, bool)
        w = np.concatenate([np.full(len(d[0]), d[3]) for d in use]) if use else np.zeros(0)
        if len(set(y.tolist())) < 2:
            return None
        return LogisticRegression(C=0.3, max_iter=2000).fit(x, y, sample_weight=w / w.mean())

    def fold(key: str) -> int:
        return hashlib.sha256(key.rsplit("_", 1)[0].encode()).digest()[0] % 5

    full = fit(list(data))
    models = {f: fit([k for k in data if fold(k) != f]) for f in range(5)}
    rows = []
    for v in views:
        cs, x, _ = data[v.key][:3] if v.key in data else (*rows_of(v.key, outs, names)[:2], None)
        m = models[fold(v.key)] if v.key in data else full
        if cs and m is not None:
            apply(cs, x, m.coef_[0], float(m.intercept_[0]))
        rows.append({"parcel_id": v.parcel_id, "view": v.view, "candidates": cs})
    write_jsonl(Path(out), rows)
    if full is not None:
        saved = {"names": names, "coef": full.coef_[0].tolist(), "intercept": float(full.intercept_[0])}
        Path(out).with_suffix(".model.json").write_text(json.dumps(saved))
    n_pos = int(sum(d[2].sum() for d in data.values()))
    print(
        json.dumps(
            {"out": out, "dev_views": len(data), "candidates": sum(len(d[0]) for d in data.values()), "true": n_pos}
        )
    )


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3:])
