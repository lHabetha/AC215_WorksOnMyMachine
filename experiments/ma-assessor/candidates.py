"""Candidates of several first-look runs of vlm.py, put together per view without doubles, for crops.py + verify.py.

    python candidates.py <out.jsonl> --min 30 [--only ids.txt] [--prefix c] run1.jsonl run2.jsonl ...

Two pointers are the same thing when their groups of kinds match and their boxes overlap clearly (intersection over the
smaller box at least 0.4) or their centres are closer than half the smaller box. Doubles keep the box of the surest
pointer; `votes` counts the runs and `first` is the highest certainty. Site-wide pointers (over 45 % of the picture)
are kept once.
"""

import argparse
import json
from collections import defaultdict
from pathlib import Path

GROUP = {"new_building": "building", "addition": "building", "outbuilding": "building", "site_work": "ground",
         "paving": "ground", "deck": "ground"}  # fmt: skip


def same(a: dict, b: dict) -> bool:
    if GROUP.get(a["kind"], a["kind"]) != GROUP.get(b["kind"], b["kind"]):
        return False
    (l, t, r, o), (x, y, u, v) = a["box"], b["box"]
    iw, ih = min(r, u) - max(l, x), min(o, v) - max(t, y)
    sa, sb = (r - l) * (o - t), (u - x) * (v - y)
    if iw > 0 and ih > 0 and iw * ih >= 0.4 * min(sa, sb) and min(sa, sb) >= 0.12 * max(sa, sb):
        return True
    near = 0.5 * min(max(r - l, o - t), max(u - x, v - y))
    return abs((l + r) - (x + u)) / 2 < near and abs((t + o) - (y + v)) / 2 < near


def clean(box: list[int]) -> list[int] | None:
    if len(box) != 4:
        return None
    l, t, r, b = (min(1000, max(0, int(v))) for v in box)
    l, r, t, b = min(l, r), max(l, r), min(t, b), max(t, b)
    return [l, t, r, b] if r - l >= 4 and b - t >= 4 else None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--min", type=int, default=30)
    ap.add_argument("--only")
    ap.add_argument("--prefix", default="c")
    a = ap.parse_args()
    only = set(Path(a.only).read_text().split()) if a.only else None
    by = defaultdict(list)
    bad = 0
    for k, run in enumerate(a.runs):
        seen = set()
        for line in open(run):
            r = json.loads(line)
            key = (r["parcel_id"], r["view"])
            if not r.get("answer") or (only and key[0] not in only) or key in seen:
                continue
            seen.add(key)
            for c in r["answer"]["changes"]:
                box = clean(c["box"])
                if box is None:
                    bad += 1
                elif c["certainty"] >= a.min:
                    by[key].append({"kind": c["kind"], "box": box, "first": c["certainty"], "runs": {k}})
    n = 0
    with open(a.out, "w") as f:
        for (pid, view), cs in sorted(by.items()):
            kept: list[dict] = []
            for c in sorted(cs, key=lambda c: -c["first"]):
                for q in kept:
                    if same(c, q):
                        q["runs"] |= c["runs"]
                        break
                else:
                    kept.append(c)
            for i, c in enumerate(kept):
                n += 1
                f.write(json.dumps({"id": f"{a.prefix}-{pid}-{view}-{i}", "parcel_id": pid, "view": view,
                                    "kind": c["kind"], "box": c["box"], "first": c["first"],
                                    "votes": len(c["runs"])}) + "\n")  # fmt: skip
    print(f"{n} candidates on {len(by)} views ({bad} pointers without a usable box)")


if __name__ == "__main__":
    main()
