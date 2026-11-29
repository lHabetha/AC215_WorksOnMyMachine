"""Score every method once on the TEST half, with the same labels, properties and scorer. Nothing is tuned here.

    python final_test.py <labels/final.jsonl> <product results.jsonl> <product predictions.jsonl> <out.json> \
        [--rehearse] name=predictions.jsonl ...

Thresholds: the product uses its own (60 = likely, 20 = possible). Every other method uses the score with the best F1
for "any change" on DEV. --rehearse runs all of it on DEV instead of TEST, to find bugs before TEST is read.
A TEST run refuses to start when <out.json> exists: TEST is reported once.
"""

import argparse
import json
from pathlib import Path

import numpy as np
from score import GROUP, KINDS, VALUE, Data, ap, rates, with_ci


def rows_of(path: str) -> list[dict]:
    return [json.loads(x) for x in Path(path).read_text().splitlines() if x]


def best_cut(t: np.ndarray, s: np.ndarray, w: np.ndarray) -> float:
    best = (-1.0, 0.5)
    for cut in sorted({float(x) for x in s[~np.isnan(t)] if x > 0}):
        r = rates(t, s, w, cut)
        p, q = r["precision"], r["recall"]
        f1 = 2 * p * q / (p + q) if p + q > 0 else 0.0
        best = max(best, (f1, cut))
    return best[1]


def ap_interval(d: Data, kinds: set[str] | None, base: Data | None = None, draws: int = 1000) -> list[float]:
    """90 % interval of the AP, or of (base AP - this AP) on the same drawn properties."""
    t, s = d.any_change(kinds)
    ok = np.flatnonzero(~np.isnan(t))
    s0 = base.any_change(kinds)[1] if base else None
    rng, out = np.random.default_rng(0), []
    for _ in range(draws):
        i = rng.choice(ok, len(ok))
        x = ap(t[i], s[i], d.w[i])
        if s0 is not None:
            x = ap(t[i], s0[i], d.w[i]) - x
        if x == x:
            out.append(x)
    return [float(np.percentile(out, 5)), float(np.percentile(out, 95))]


def none_and_size(d: Data, labels: str, split: str, results: str) -> dict:
    status = {r["parcel_id"]: r["status"] for r in rows_of(results)}
    by: dict[str, dict] = {}
    for r in rows_of(labels):
        if r["split"] == split:
            p = by.setdefault(r["parcel_id"], {"w": r["weight"], "sure": False, "open": False})
            p["sure"] |= r["verdict"] == "change"
            p["open"] |= r["verdict"] == "unclear"
    out: dict = {"status": {}}
    for pid in by:
        k = status.get(pid, "not_checked")
        out["status"][k] = out["status"].get(k, 0) + 1
    none = [p for pid, p in by.items() if status.get(pid) == "none"]
    clear = [p for p in none if p["sure"] or not p["open"]]
    w, ok = np.array([p["w"] for p in clear]), np.array([not p["sure"] for p in clear])
    rng = np.random.default_rng(0)
    boot = []
    for _ in range(1000):
        i = rng.choice(len(w), len(w))
        boot.append((w[i] * ok[i]).sum() / w[i].sum())
    out["none_right"] = {
        "properties": len(none),
        "unclear_left_out": len(none) - len(clear),
        "missed": int((~ok).sum()),
        "share": float((w * ok).sum() / w.sum()),
        "ci": [float(np.percentile(boot, 5)), float(np.percentile(boot, 95))],
    }
    _, _, sizes = d.matches(0.6)
    e = np.array([abs(p / q - 1) for _, p, q, outlined in sizes if outlined and q > 0])
    out["size"] = (
        {
            "n": len(e),
            "median_error": float(np.median(e)),
            "p90_error": float(np.percentile(e, 90)),
            "within_30pct": float((e <= 0.3).mean()),
        }
        if len(e)
        else {"n": 0}
    )
    return out


def reliability(d: Data) -> list[dict]:
    """Per finding of the product: what it said against how often a labelled change of its group is there."""
    rows = []
    for x, w in zip(d.p, d.w, strict=True):
        for q in x["pred"]:
            if q["geom"] is None:
                continue
            near = [
                c
                for c in x["truth"]
                if c["view"] == q["view"] and c["geom"] is not None and c["geom"].distance(q["geom"]) <= 2.5 / q["m"]
            ]
            g = GROUP.get(q["kind"], q["kind"])
            if any(c["sure"] and GROUP.get(c["kind"], c["kind"]) == g for c in near):
                rows.append((q["score"], 1.0, w))
            elif not any(not c["sure"] for c in near) and "unclear" not in x["verdicts"]:
                rows.append((q["score"], 0.0, w))
    out = []
    for lo, hi in ((0.2, 0.6), (0.6, 0.9), (0.9, 1.01)):
        b = np.array([r for r in rows if lo <= r[0] < hi])
        if len(b):
            out.append(
                {
                    "from": lo,
                    "to": min(hi, 1.0),
                    "n": len(b),
                    "said": float(np.average(b[:, 0], weights=b[:, 2])),
                    "was": float(np.average(b[:, 1], weights=b[:, 2])),
                }
            )
    return out


def main() -> None:
    a = argparse.ArgumentParser()
    for x in ("labels", "results", "preds", "out"):
        a.add_argument(x)
    a.add_argument("methods", nargs="*")
    a.add_argument("--rehearse", action="store_true")
    o = a.parse_args()
    split = "dev" if o.rehearse else "test"
    if not o.rehearse and Path(o.out).exists():
        raise SystemExit(f"{o.out} exists: TEST was already reported")
    prod = Data(o.labels, o.preds, split)
    rep: dict = {"split": split, "properties": len(prod.p), "product": {}, "methods": {}}
    for name, cut in (("likely", 0.6), ("likely_or_possible", 0.2)):
        r = {
            "any change": with_ci(*prod.any_change(), prod.w, cut),
            "building/pool/deck": with_ci(*prod.any_change(VALUE), prod.w, cut),
        }
        for k in KINDS:
            r[k] = with_ci(*prod.kind(k), prod.w, cut)
        rep["product"][name] = r
    ok, n, _ = prod.matches(0.6)
    rep["product"] |= {"place_right": [ok, n], "reliability": reliability(prod)}
    rep["product"] |= none_and_size(prod, o.labels, split, o.results)
    for spec in [f"product={o.preds}", *o.methods]:
        name, path = spec.split("=", 1)
        dev, d = Data(o.labels, path, "dev"), Data(o.labels, path, split)
        row: dict = {"views_without_answer": d.missing}
        for label, kinds in (("any change", None), ("building/pool/deck", VALUE)):
            cut = 0.6 if name == "product" else best_cut(*dev.any_change(kinds), dev.w)
            t, s = d.any_change(kinds)
            x = with_ci(t, s, d.w, cut)
            x |= {"cut": cut, "ap_ci": ap_interval(d, kinds)}
            if name != "product":
                x["product_ap_minus_this_ci"] = ap_interval(d, kinds, prod)
            row[label] = x
        rep["methods"][name] = row
    Path(o.out).write_text(json.dumps(rep, indent=1))
    show(rep)


def show(rep: dict) -> None:
    f = lambda v: "-" if v is None or v != v else f"{v:.2f}"  # noqa: E731
    i = lambda v: f"({f(v[0])} to {f(v[1])})" if v else ""  # noqa: E731
    print(f"split {rep['split']}, {rep['properties']} properties")
    for name in ("likely", "likely_or_possible"):
        print(f"-- product, {name}")
        for k, r in rep["product"][name].items():
            print(
                f"{k:20s} true {r['n_true']:3d} hit {r['n_hit']:3d}  P {f(r['precision'])} {i(r['precision_ci'])}  "
                f"R {f(r['recall'])} {i(r['recall_ci'])}  no-change right {f(r['no_change_right'])}"
            )
    print({k: rep["product"][k] for k in ("place_right", "status", "none_right", "size", "reliability")})
    for label in ("any change", "building/pool/deck"):
        print(f"-- methods, {label}")
        for name, row in rep["methods"].items():
            r = row[label]
            print(
                f"{name:22s} AP {f(r['ap'])} {i(r['ap_ci'])}  P {f(r['precision'])} R {f(r['recall'])} at {f(r['cut'])}"
                f"  missing {row['views_without_answer']}  product-this {i(r.get('product_ap_minus_this_ci'))}"
            )


if __name__ == "__main__":
    main()
