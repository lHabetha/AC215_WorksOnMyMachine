"""Join pool pointers, without the places where a close-up check already confirmed a pool.

    python pool_merge.py <photos.jsonl> <agent checks, comma separated> <calibration.json> <out.jsonl> <prefix> <in.jsonl> ...

A pointer is dropped when a confirmed pool outline (probability 0.2 or more) on the same property lies within 3 m of its
box, or when an earlier pool pointer in the list overlaps it. The inputs come in order of trust. Ids are made new.
"""

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from shapely.geometry import box

from calibrate import features, ground, probability


def rows(path: str) -> list[dict]:
    return [json.loads(x) for x in Path(path).read_text().splitlines() if x]


def main(photos: str, checks: str, cal: str, out: str, prefix: str, *inputs: str) -> None:
    ext = {(r["parcel_id"], r["view"]): (r["west"], r["south"], r["east"], r["north"]) for r in rows(photos)}
    model = json.loads(Path(cal).read_text())
    done = defaultdict(list)
    for f in checks.split(","):
        for v in rows(f):
            a = v["answer"]
            g = ground(a, v["bounds"])
            if a["verdict"] == "real_change" and a["kind"] == "pool" and g is not None:
                if probability(model, features(v, None)) >= 0.2:
                    done[v["cand"]["parcel_id"]].append(g)
    stats, n, kept, seen = Counter(), Counter(), [], defaultdict(list)
    for f in inputs:
        for c in rows(f):
            if c["kind"] != "pool":
                continue
            pid, view = c["parcel_id"], c["view"]
            w, _, e, top = ext[(pid, view)]
            s = (e - w) / 1000
            b = box(w + c["box"][0] * s, top - c["box"][3] * s, w + c["box"][2] * s, top - c["box"][1] * s)
            if any(g.distance(b) <= 3 for g in done[pid]):
                stats["a pool is already confirmed there"] += 1
            elif any(q.intersection(b).area > 0.3 * min(q.area, b.area) for q in seen[pid]):
                stats["double"] += 1
            else:
                seen[pid].append(b)
                kept.append({**c, "id": f"{prefix}-{pid}-{view}-{n[pid]}"})
                n[pid] += 1
                stats[f"kept, {c.get('source', '?')}"] += 1
    Path(out).write_text("".join(json.dumps(c) + "\n" for c in kept))
    print(len(kept), "pool pointers on", len(n), "properties", dict(stats))


if __name__ == "__main__":
    main(*sys.argv[1:])
