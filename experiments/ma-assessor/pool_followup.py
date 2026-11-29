"""Pool pointers from what the agents wrote, for pools that no finding names.

A close-up check saves one change per row: the one that its pointer means. A row for a terrace can therefore say
"new patio around a new pool" without any pool finding, and a search for pools misses the property. On 29 Nov 2026,
133 properties had such a row. This script makes one pool pointer for each such property, at the same place. The
close-up check decides again (some rows mean an old pool).

    python pool_followup.py <MA_HOME> <calibration.json> <sets, comma separated> <skip ids.txt> <out.jsonl> <id prefix>
"""

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from calibrate import features, probability

POOL = re.compile(r"\bpools?\b", re.I)
NOT_A_POOL = re.compile(r"pool (house|table)s?|whirlpool", re.I)


def rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines() if x]


def main(home: str, cal: str, sets: str, skip: str, out: str, prefix: str) -> None:
    chk, model = Path(home) / "chk", json.loads(Path(cal).read_text())
    left_out = set(Path(skip).read_text().split())
    with_pool: set[str] = set()
    hits = defaultdict(list)
    for s in sets.split(","):
        cand = {r["id"]: r for r in rows(chk / f"chk_{s}/items.jsonl")}
        for f in sorted((chk / "out").glob(f"{s}.*.jsonl")):
            for r in rows(f):
                c = cand[r["id"]]["cand"]
                if r["verdict"] != "real_change":
                    continue
                if r.get("kind") == "pool":
                    v = {"cand": c, "answer": r, "bounds": cand[r["id"]]["bounds"]}
                    if probability(model, features(v, None)) >= 0.2:
                        with_pool.add(c["parcel_id"])
                    continue
                now = f"{r.get('after', '')} {r.get('summary', '')}"
                if POOL.search(NOT_A_POOL.sub("", now)) and not POOL.search(r.get("before", "")):
                    hits[c["parcel_id"]].append((r["certainty"], c))
    kept = {p: h for p, h in hits.items() if p not in with_pool and p not in left_out}
    with open(out, "w") as fh:
        for pid, h in sorted(kept.items()):
            c = max(h, key=lambda x: x[0])[1]
            fh.write(json.dumps({"id": f"{prefix}-{pid}-{c['view']}-0", "parcel_id": pid, "view": c["view"], "kind": "pool",
                                 "box": c["box"], "first": 70, "votes": 1, "source": "pool in another row"}) + "\n")  # fmt: skip
    print(f"{len(hits)} properties mention a new pool in a row of another kind, {len(kept)} get a pool pointer "
          f"({sum(p in with_pool for p in hits)} have a pool finding, {sum(p in left_out for p in hits)} are left out)")  # fmt: skip


if __name__ == "__main__":
    main(*sys.argv[1:7])
