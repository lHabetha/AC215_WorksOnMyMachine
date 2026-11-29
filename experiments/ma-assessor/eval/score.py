"""Score any method on the evaluation set (labels: LABELING.md, sampling and weights: sample_enriched.py).

    python score.py <labels/final.jsonl> <predictions.jsonl> [--split dev|test|all] [--min 50] [--json out.json]

Predictions, one JSON line per view: {"parcel_id", "view", "candidates": [{"kind", "score": 0..1, "poly" or "box"}]},
or an output file of vlm.py. Rules:
- The unit is the property (all its views together): that is what an assessor opens. Every number is weighted, so it
  stands for all of Barnstable; 90 % intervals are from 1,000 bootstrap draws of properties.
- A property whose only labels are unsure ("unclear") counts neither for nor against a method for "any change".
- Per kind, a property is positive with a SURE label of that kind. A prediction on a property with an unsure label of
  the same group does not count as wrong. Kinds that people mix up share a group when GROUP says so ("grouped" lines).
- "place": of the true detections, the share whose centre lies inside, or within 2.5 m of, a labelled outline.
- Size error: |predicted / labelled area - 1| for matched findings (only for predictions with an outline).
"""

import argparse
import json
from collections import defaultdict

import numpy as np
from shapely.geometry import Polygon, box

KINDS = ["new_building", "addition", "outbuilding", "pool", "deck", "solar", "paving", "dock", "demolition",
         "site_work", "other"]  # fmt: skip
GROUP = {"new_building": "building", "addition": "building", "outbuilding": "building", "site_work": "site_or_removed",
         "demolition": "site_or_removed", "deck": "deck_or_paving", "paving": "deck_or_paving"}  # fmt: skip
VALUE = {"new_building", "addition", "outbuilding", "pool", "deck"}  # what the product is about first


def polygon(o: dict) -> Polygon | None:
    if o.get("poly") and len(o["poly"]) >= 3:
        p = Polygon(o["poly"])
    elif o.get("where") and len(o["where"]) >= 3:
        p = Polygon(o["where"])
    elif o.get("box"):
        l, t, r, b = o["box"]
        p = box(min(l, r), min(t, b), max(l, r), max(t, b))
    else:
        return None
    p = p if p.is_valid else p.buffer(0)
    return None if p.is_empty else p


def load_predictions(path: str) -> dict[tuple[str, int], list[dict]]:
    out: dict[tuple[str, int], list[dict]] = {}
    for line in open(path):
        r = json.loads(line)
        if "candidates" in r:
            c = r["candidates"]
        elif r.get("answer"):
            c = [{**x, "score": x["certainty"] / 100} for x in r["answer"]["changes"]]
        else:
            continue
        out[(r["parcel_id"], r["view"])] = c
    return out


class Data:
    def __init__(self, labels: str, preds: str, split: str) -> None:
        pred = load_predictions(preds)
        props: dict[str, dict] = {}
        self.missing = 0
        for line in open(labels):
            r = json.loads(line)
            if split != "all" and r["split"] != split:
                continue
            p = props.setdefault(r["parcel_id"], {"w": r["weight"], "truth": [], "pred": [], "verdicts": set()})
            p["verdicts"].add(r["verdict"])
            m = r["width_m"] / 1000
            p["truth"] += [{**c, "view": r["view"], "m": m, "geom": polygon(c)} for c in r["changes"]]
            if (r["parcel_id"], r["view"]) not in pred:
                self.missing += 1
            p["pred"] += [{**c, "view": r["view"], "m": m, "geom": polygon(c)}
                          for c in pred.get((r["parcel_id"], r["view"]), [])]  # fmt: skip
        self.p = list(props.values())
        self.w = np.array([x["w"] for x in self.p])

    def any_change(self, kinds: set[str] | None = None):
        """(truth 1/0/nan, best score) per property."""
        t, s = [], []
        for x in self.p:
            tr = [c for c in x["truth"] if kinds is None or c["kind"] in kinds]
            sure = any(c["sure"] for c in tr)
            unsure = bool(tr) or (kinds is None and "unclear" in x["verdicts"])
            t.append(1.0 if sure else np.nan if unsure else 0.0)
            s.append(max([c["score"] for c in x["pred"] if kinds is None or c["kind"] in kinds], default=0.0))
        return np.array(t), np.array(s)

    def kind(self, k: str, grouped: bool = False):
        g = (lambda v: GROUP.get(v, v)) if grouped else (lambda v: v)
        t, s = [], []
        for x in self.p:
            sure = any(c["sure"] and g(c["kind"]) == g(k) for c in x["truth"])
            near = any(GROUP.get(c["kind"], c["kind"]) == GROUP.get(k, k) and not c["sure"] for c in x["truth"])
            t.append(1.0 if sure else np.nan if near else 0.0)
            s.append(max([c["score"] for c in x["pred"] if g(c["kind"]) == g(k)], default=0.0))
        return np.array(t), np.array(s)

    def matches(self, cut: float):
        """(hits with a place check, hits, relative size errors, predicted and labelled square feet)."""
        ok = n = 0
        sizes = []
        for x in self.p:
            for c in x["truth"]:
                if not c["sure"] or c["geom"] is None:
                    continue
                same = [q for q in x["pred"] if q["score"] >= cut and q["geom"] is not None
                        and GROUP.get(q["kind"], q["kind"]) == GROUP.get(c["kind"], c["kind"])]  # fmt: skip
                if not same:
                    continue
                n += 1
                here = [q for q in same if q["view"] == c["view"]
                        and c["geom"].buffer(2.5 / c["m"]).contains(q["geom"].centroid)]  # fmt: skip
                if here:
                    ok += 1
                    q = max(here, key=lambda q: q["score"])
                    k = c["m"] ** 2 * 10.7639
                    sizes.append((c["kind"], q["geom"].area * k, c["geom"].area * k, bool(q.get("poly"))))
        return ok, n, sizes


def ap(t: np.ndarray, s: np.ndarray, w: np.ndarray) -> float:
    o = np.argsort(-s, kind="stable")
    t, w = t[o], w[o]
    tp, fp = np.cumsum(w * t), np.cumsum(w * (1 - t))
    if tp[-1] == 0:
        return float("nan")
    prec = tp / (tp + fp)
    return float((prec * w * t).sum() / tp[-1])


def rates(t: np.ndarray, s: np.ndarray, w: np.ndarray, cut: float) -> dict[str, float]:
    ok = ~np.isnan(t)
    t, s, w = t[ok], s[ok], w[ok]
    hit = s >= cut
    tp, fp, fn = (w * t * hit).sum(), (w * (1 - t) * hit).sum(), (w * t * ~hit).sum()
    tn = (w * (1 - t) * ~hit).sum()
    d = lambda a, b: float(a / b) if b > 0 else float("nan")  # noqa: E731
    return {"precision": d(tp, tp + fp), "recall": d(tp, tp + fn), "no_change_right": d(tn, tn + fp),
            "flagged": d(tp + fp, w.sum()), "ap": ap(t, s, w), "n_true": int(t.sum()),
            "n_hit": int(hit.sum()), "n": len(t)}  # fmt: skip


def with_ci(t: np.ndarray, s: np.ndarray, w: np.ndarray, cut: float, draws: int = 1000) -> dict:
    r: dict = rates(t, s, w, cut)
    rng = np.random.default_rng(0)
    ok = np.flatnonzero(~np.isnan(t))
    b = defaultdict(list)
    for _ in range(draws):
        i = rng.choice(ok, len(ok))
        x = rates(t[i], s[i], w[i], cut)
        for k in ("precision", "recall", "no_change_right"):
            b[k].append(x[k])
    for k, v in b.items():
        v = np.array(v)
        v = v[~np.isnan(v)]
        r[k + "_ci"] = [float(np.percentile(v, 5)), float(np.percentile(v, 95))] if len(v) > 20 else None
    return r


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("labels")
    a.add_argument("preds")
    a.add_argument("--split", default="all")
    a.add_argument("--min", type=float, default=50, help="threshold, 0 to 100")
    a.add_argument("--json")
    a.add_argument("--brief", action="store_true")
    o = a.parse_args()
    d, cut = Data(o.labels, o.preds, o.split), o.min / 100
    out: dict = {"file": o.preds, "split": o.split, "min": o.min, "properties": len(d.p), "views_without_answer": d.missing}
    f = lambda v: " -- " if v is None or v != v else f"{v:.2f}"  # noqa: E731
    ci = lambda r, k: f"{f(r[k])} [{f(r[k + '_ci'][0])}-{f(r[k + '_ci'][1])}]" if r.get(k + "_ci") else f(r[k])  # noqa: E731

    def line(name: str, t: np.ndarray, s: np.ndarray) -> None:
        r = with_ci(t, s, d.w, cut, 200 if o.brief else 1000)
        out[name] = r
        print(f"{name:22s} true {r['n_true']:3d} hit {r['n_hit']:3d}  P {ci(r, 'precision'):18s} R {ci(r, 'recall'):18s} "
              f"none-right {f(r['no_change_right'])}  flagged {f(r['flagged'])}  AP {f(r['ap'])}")  # fmt: skip

    print(f"{o.preds}  split={o.split} threshold={o.min:.0f}  {len(d.p)} properties, {d.missing} views without an answer")
    line("any change", *d.any_change())
    line("building/pool/deck", *d.any_change(VALUE))
    if not o.brief:
        for k in KINDS:
            line(k, *d.kind(k))
        for k in ("addition", "deck", "demolition"):
            line("grouped: " + GROUP[k], *d.kind(k, True))
    ok, n, sizes = d.matches(cut)
    out["place_right"] = ok / n if n else None
    outlined = [x for x in sizes if x[3]]
    out["size"] = {"n": len(outlined)}
    if outlined:
        e = np.array([abs(p / q - 1) for _, p, q, _ in outlined if q > 0])
        out["size"] |= {"median_abs_error": float(np.median(e)), "within_30pct": float((e <= 0.3).mean())}
    print(f"place right {ok}/{n};  size {out['size']}")
    if o.json:
        with open(o.json, "w") as fh:
            json.dump(out, fh, indent=1)


if __name__ == "__main__":
    main()
