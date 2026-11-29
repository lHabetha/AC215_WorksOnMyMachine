"""The second part of the evaluation set, drawn from the same random frame of 4,000 parcels.

Strata of the frame (by parcel): a = a strong sign of change from ANY of three independent sources (Haiku's first look
at 70+ for a structural kind, a MassGIS building outline drawn from the 2025 photo, YEAR_BUILT of 2023 or later);
b = any Haiku candidate at 50+; c = the rest. The first part (400 random parcels) falls into all three. This script
draws 200 more from a and 100 more from b. Weight of a labelled parcel = parcels in its stratum / labelled parcels in
its stratum, so weighted numbers stand for all of Barnstable. dev/test: half of each stratum, at random.

    python sample_enriched.py <ma-data dir>  ->  labels/sample.jsonl, labels/lab_enrich.txt
"""

import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

import geopandas as gpd
import pandas as pd

STRUCT = {"new_building", "addition", "outbuilding", "pool", "demolition", "dock", "solar"}


def main(root: str) -> None:
    d = Path(root)
    frame = (d / "frame4000.txt").read_text().split()
    views, best, strong = defaultdict(set), defaultdict(int), defaultdict(int)
    for line in open(d / "vlm/frame_haiku_low_v1.jsonl"):
        r = json.loads(line)
        views[r["parcel_id"]].add(r["view"])
        for c in (r["answer"] or {}).get("changes", []):
            best[r["parcel_id"]] = max(best[r["parcel_id"]], c["certainty"])
            if c["kind"] in STRUCT:
                strong[r["parcel_id"]] = max(strong[r["parcel_id"]], c["certainty"])
    p = gpd.read_parquet(d / "base/parcels.parquet")
    p = p[p.LOC_ID.isin(frame)]
    s = gpd.read_parquet(d / "base/structures.parquet")
    s = s[s.SOURCEDATE == 20250400]
    outlined = set(gpd.sjoin(s.set_geometry(s.representative_point()), p[["LOC_ID", "geometry"]]).LOC_ID)
    r = pd.read_parquet(d / "base/records.parquet")
    built = set(r[(r.town_id == 20) & (r.YEAR_BUILT >= 2023)].LOC_ID)
    stratum = {x: "a" if strong[x] >= 70 or x in outlined or x in built else "b" if best[x] >= 50 else "c" for x in frame}
    random_part = {json.loads(x)["parcel_id"] for x in open(d / "labels/lab_random/items.jsonl")}
    rng = random.Random(20261129)
    enrich = []
    for st, n in (("a", 200), ("b", 100)):
        pool = sorted(x for x in frame if stratum[x] == st and x not in random_part)
        enrich += rng.sample(pool, min(n, len(pool)))
    total = Counter(stratum.values())
    labelled = sorted(random_part | set(enrich))
    have = Counter(stratum[x] for x in labelled)
    by = defaultdict(list)
    for x in labelled:
        by[stratum[x]].append(x)
    split = {}
    for xs in by.values():
        rng.shuffle(xs)
        split |= {x: "dev" if i < len(xs) / 2 else "test" for i, x in enumerate(xs)}
    with open(d / "labels/sample.jsonl", "w") as f:
        for x in labelled:
            f.write(json.dumps({"parcel_id": x, "stratum": stratum[x], "part": "random" if x in random_part else "enriched",
                                "weight": round(total[stratum[x]] / have[stratum[x]], 4), "split": split[x]}) + "\n")  # fmt: skip
    (d / "labels/lab_enrich.txt").write_text("".join(f"{x} {v}\n" for x in sorted(enrich) for v in sorted(views[x])))
    print("frame", dict(total), "| labelled", dict(have), "| random part", dict(Counter(stratum[x] for x in random_part)))
    print("outlined 2025:", len(outlined & set(frame)), "built 2023+:", len(built & set(frame)))


if __name__ == "__main__":
    main(sys.argv[1])
