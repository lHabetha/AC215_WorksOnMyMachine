"""Bring the two blind label passes together (LABELING.md).

    python merge.py <labels dir> disputes   -> merged.json, disputes.jsonl (candidates for crops.py, with both claims)
    python merge.py <labels dir> final      -> final.jsonl, agreement.json (needs rulings.jsonl for every dispute)

A finding on which both passes agree (same group of kinds, outlines that touch within 2.5 m, both sure) is settled.
Every other finding of either pass is a dispute and gets a ruling from a third look at close-ups:
{"id": "...", "real": "yes | unsure | no", "kind": "...", "where": [[x, y], ...] | null (null keeps the outline)}.
A view with no finding in either pass is `none`; `unclear` from both passes without a finding stays `unclear`.
"""

import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

from score import GROUP, polygon


SETS = os.environ.get("MA_SETS", "lab_random,lab_enrich").split(",")  # one set alone: for an early look


def load(d: Path) -> tuple[dict, dict]:
    items = {}
    for s in SETS:
        for line in open(d / s / "items.jsonl"):
            r = json.loads(line)
            items[(r["parcel_id"], r["view"])] = r
    out: dict[str, dict] = {"opus": {}, "fable": {}}
    for f in sorted((d / "out").glob("lab_*.jsonl")):
        if f.name.split(".")[0] not in SETS:
            continue
        who = f.name.split(".")[1]
        for line in open(f):
            if line.strip():
                r = json.loads(line)
                out[who][(r["parcel_id"], int(r["view"]))] = r
    return items, out


def group(k: str) -> str:
    return GROUP.get(k, k)


def pair_up(a: list[dict], b: list[dict], m: float) -> tuple[list, list[dict], list[dict]]:
    pairs, rest = [], list(b)
    left = []
    for x in a:
        gx = polygon(x)
        best = None
        for y in rest:
            gy = polygon(y)
            if group(x["kind"]) != group(y["kind"]) or gx is None or gy is None:
                continue
            if gx.distance(gy) * m <= 2.5 and (best is None or gx.intersection(gy).area > best[0]):
                best = (gx.intersection(gy).area, y)
        if best:
            pairs.append((x, best[1]))
            rest.remove(best[1])
        else:
            left.append(x)
    return pairs, left, rest


def main(root: str, step: str) -> None:
    d = Path(root)
    items, lab = load(d)
    sample = {json.loads(x)["parcel_id"]: json.loads(x) for x in open(d / "sample.jsonl")}
    miss = {w: [k for k in items if k not in lab[w]] for w in lab}
    print("views", len(items), "| missing", {w: len(v) for w, v in miss.items()})
    if any(miss.values()):
        raise SystemExit("labels are not complete")
    merged, disputes, st = {}, [], Counter()
    for key, it in sorted(items.items()):
        a, b, m = lab["opus"][key], lab["fable"][key], it["width_m"] / 1000
        pairs, la, lb = pair_up(a["changes"], b["changes"], m)
        agreed, open_ = [], []
        for x, y in pairs:
            if x["sure"] and y["sure"] and x["kind"] == y["kind"]:
                # keep the outline that is closer to the other one's size: the smaller of the two, traced tighter
                agreed.append(min((x, y), key=lambda c: polygon(c).area))
            else:
                open_.append((x, y))
        open_ += [(x, None) for x in la] + [(None, y) for y in lb]
        st["agreed"] += len(agreed)
        st["disputed"] += len(open_)
        st["both none"] += not a["changes"] and not b["changes"]
        merged[f"{key[0]}/{key[1]}"] = {"agreed": agreed, "n_open": len(open_),
                                        "verdicts": [a["verdict"], b["verdict"]], "notes": [a.get("note"), b.get("note")]}  # fmt: skip
        for i, (x, y) in enumerate(open_):
            g = [polygon(c) for c in (x, y) if c and polygon(c) is not None]
            if not g:
                continue
            u = g[0] if len(g) == 1 else g[0].union(g[1])
            claims = [{k: c[k] for k in ("kind", "what", "sure", "where")} if c else None for c in (x, y)]
            swap = (sum(map(ord, key[0])) + i) % 2  # the ruler must not know which pass said what
            disputes.append({"id": f"D{len(disputes):03d}", "parcel_id": key[0], "view": key[1],
                             "box": [round(v) for v in u.bounds], "kind": (x or y)["kind"],
                             "claims": claims[::-1] if swap else claims})  # fmt: skip
    print(dict(st))
    same = Counter()
    for key in items:
        va, vb = lab["opus"][key]["verdict"], lab["fable"][key]["verdict"]
        same[f"{va}/{vb}"] += 1
    n = len(items)
    agree = sum(v for k, v in same.items() if k.split("/")[0] == k.split("/")[1]) / n
    pa, pb = Counter(lab["opus"][k]["verdict"] for k in items), Counter(lab["fable"][k]["verdict"] for k in items)
    pe = sum(pa[v] * pb[v] for v in pa) / n**2
    print("verdicts (opus/fable):", dict(same), f"| same verdict {agree:.3f}, kappa {(agree - pe) / (1 - pe):.3f}")
    if step == "disputes":
        (d / "merged.json").write_text(json.dumps(merged))
        with open(d / "disputes.jsonl", "w") as f:
            for x in disputes:
                f.write(json.dumps(x) + "\n")
        print(len(disputes), "disputes, per kind", dict(Counter(x["kind"] for x in disputes)))
        return
    rule = {}
    for f in sorted((d / "rulings").glob("*.jsonl")):  # a later file (the final review) overrides an earlier one
        for line in open(f):
            if line.strip():
                r = json.loads(line)
                rule[r["id"]] = r
    missing = [x["id"] for x in disputes if x["id"] not in rule]
    if missing:
        raise SystemExit(f"{len(missing)} disputes without a ruling: {missing[:10]}")
    extra = defaultdict(list)
    res = Counter()
    for x in disputes:
        r = rule[x["id"]]
        res[r["real"]] += 1
        if r["real"] == "no":
            continue
        c = next(c for c in x["claims"] if c)
        extra[f"{x['parcel_id']}/{x['view']}"].append(
            {"kind": r["kind"], "what": c["what"], "sure": r["real"] == "yes", "where": r.get("where") or c["where"]}
        )
    drop = json.loads((d / "rulings/drop.json").read_text()) if (d / "rulings/drop.json").exists() else {}
    with open(d / "final.jsonl", "w") as f:
        for key, it in sorted(items.items()):
            k = f"{key[0]}/{key[1]}"
            ch = [c for c in merged[k]["agreed"] if f"{k}/{c['kind']}" not in drop] + extra[k]
            both_unclear = merged[k]["verdicts"] == ["unclear", "unclear"]
            v = "change" if any(c["sure"] for c in ch) else "unclear" if ch or both_unclear else "none"
            s = sample[key[0]]
            f.write(json.dumps({"parcel_id": key[0], "view": key[1], "width_m": it["width_m"], "bounds": it["bounds"],
                                "verdict": v, "changes": ch, "stratum": s["stratum"], "part": s["part"],
                                "weight": s["weight"], "split": s["split"]}) + "\n")  # fmt: skip
    (d / "agreement.json").write_text(json.dumps({"views": n, "verdict_pairs": same, "same_verdict": agree,
        "kappa": (agree - pe) / (1 - pe), "findings": st, "rulings": res, "dropped_in_review": len(drop)}, indent=1))  # fmt: skip
    print("rulings", dict(res))


if __name__ == "__main__":
    main(*sys.argv[1:3])
