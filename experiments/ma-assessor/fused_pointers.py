"""Pointers for the close-up check from the model mix (ml/batch.py, no LLM): its best candidates, as places to look.

On the DEV half (final labels), 64 % of its candidates of 0.30 or more are real, at about 175 per 1,000 views. So it
is a pointer and never a result. The close-up check decides, and these properties only get a spot check.

    python fused_pointers.py <fused.jsonl> <photos.jsonl> <done candidates, comma separated or -> <out.jsonl>
        [--min 0.3] [--per-view 4] [--skip ids.txt] [--only ids.txt]
"""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from shapely.geometry import Polygon, box


def lines(path: str) -> list[dict]:
    return [json.loads(x) for x in Path(path).read_text().splitlines() if x]


def main() -> None:
    ap = argparse.ArgumentParser()
    for x in ("fused", "photos", "done", "out"):
        ap.add_argument(x)
    ap.add_argument("--min", type=float, default=0.3)
    ap.add_argument("--per-view", type=int, default=4)
    ap.add_argument("--skip", help="parcels to leave out")
    ap.add_argument("--only", help="keep only these parcels")
    a = ap.parse_args()
    skip = set(Path(a.skip).read_text().split()) if a.skip else set()
    only = set(Path(a.only).read_text().split()) if a.only else None
    ext = {(r["parcel_id"], r["view"]): (r["west"], r["south"], r["east"], r["north"]) for r in lines(a.photos)}

    def ground(c: dict, bx: list[float]) -> Polygon:
        w, _, e, n = ext[(c["parcel_id"], c["view"])]
        s = (e - w) / 1000
        return box(w + bx[0] * s, n - bx[3] * s, w + bx[2] * s, n - bx[1] * s)

    seen = defaultdict(list)
    for f in [] if a.done == "-" else a.done.split(","):
        for c in lines(f):
            if (c["parcel_id"], c["view"]) in ext:
                seen[c["parcel_id"]].append((c["kind"], ground(c, c["box"])))
    stats: Counter = Counter()
    n: Counter = Counter()
    rows = []
    with open(a.fused) as fh:
        for r in map(json.loads, fh):
            pid, view = r["parcel_id"], r["view"]
            if pid in skip or (only is not None and pid not in only):
                continue
            if "error" in r:
                stats["view failed"] += 1
            if (pid, view) not in ext:
                stats["view without a photo in the release"] += 1
                continue
            taken = 0
            for c in r["candidates"]:
                if c["score"] < a.min or taken >= a.per_view:
                    break
                xs, ys = [p[0] for p in c["poly"]], [p[1] for p in c["poly"]]
                bx = [round(min(1000, max(0, v))) for v in (min(xs), min(ys), max(xs), max(ys))]
                if bx[2] - bx[0] < 4 or bx[3] - bx[1] < 4:
                    stats["too small"] += 1
                    continue
                g = ground({"parcel_id": pid, "view": view}, bx)
                # A terrace almost always overlaps its pool, so only another pool pointer hides a pool pointer.
                same = [q for k, q in seen[pid] if c["kind"] != "pool" or k == "pool"]
                if any(q.intersection(g).area > 0.3 * min(q.area, g.area) for q in same):
                    stats["already pointed at"] += 1
                    continue
                seen[pid].append((c["kind"], g))
                rows.append({"id": f"x-{pid}-{view}-{n[pid]}", "parcel_id": pid, "view": view, "kind": c["kind"],
                             "box": bx, "first": 70, "votes": 1, "source": "model mix",
                             "score": round(c["score"], 4)})  # fmt: skip
                n[pid] += 1
                taken += 1
    rows.sort(key=lambda x: -x["score"])
    Path(a.out).write_text("".join(json.dumps(x) + "\n" for x in rows))
    print(len(rows), "pointers on", len(n), "parcels", dict(Counter(x["kind"] for x in rows)), dict(stats))


if __name__ == "__main__":
    main()
