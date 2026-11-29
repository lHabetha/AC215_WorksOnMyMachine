"""Pointers for the close-up check from MassGIS's own work: building outlines drawn from the 2025 photo.

An outline drawn from the 2025 photo can be a new building, a grown one, or only an old one that was redrawn, so it
is a pointer and never a result (as a method on its own it reached an average precision of 0.25 on the dev half).

    python outline_pointers.py <photos.jsonl> <done candidates, comma separated or -> <out.jsonl> [min sq ft]
"""

import json
import sys
from collections import Counter, defaultdict

import geopandas as gpd
from shapely.geometry import box

BASE = "/nvme/base"


def main(photos: str, done: str, out: str, min_sqft: str = "60") -> None:
    views = defaultdict(dict)
    for r in map(json.loads, open(photos)):
        views[r["parcel_id"]][r["view"]] = (r["west"], r["south"], r["east"], r["north"])
    seen = defaultdict(list)
    for f in [] if done == "-" else done.split(","):
        for c in map(json.loads, open(f)):
            w, s, e, n = views[c["parcel_id"]][c["view"]]
            l, t, r, b = (x / 1000 * (e - w) for x in c["box"])
            seen[c["parcel_id"]].append(box(w + l, n - b, w + r, n - t))
    p = gpd.read_parquet(f"{BASE}/parcels.parquet")
    s = gpd.read_parquet(f"{BASE}/structures.parquet")
    s = s[(s.SOURCEDATE == 20250400) & (s.geometry.area * 10.7639 >= float(min_sqft))].reset_index(drop=True)
    j = gpd.sjoin(s.set_geometry(s.representative_point()), p[["LOC_ID", "town", "geometry"]], predicate="within")
    n, towns, skipped, k = 0, Counter(), Counter(), Counter()
    with open(out, "w") as f:
        for i, pid, town in zip(j.index, j.LOC_ID, j.town, strict=True):
            g = s.geometry.iloc[i]
            c = g.centroid
            fit = [v for v, (w, so, e, no) in sorted(views[pid].items()) if w <= c.x <= e and so <= c.y <= no]
            if not fit:
                skipped["outside every view"] += 1
                continue
            if any(q.intersection(g).area > 0.3 * g.area for q in seen[pid]):
                skipped["already checked"] += 1
                continue
            w, so, e, no = views[pid][fit[0]]
            x0, y0, x1, y1 = g.bounds
            bx = [round((x0 - w) / (e - w) * 1000), round((no - y1) / (no - so) * 1000),
                  round((x1 - w) / (e - w) * 1000), round((no - y0) / (no - so) * 1000)]  # fmt: skip
            bx = [min(1000, max(0, v)) for v in bx]
            f.write(json.dumps({"id": f"o-{pid}-{k[pid]}", "parcel_id": pid, "view": fit[0], "kind": "building",
                                "box": bx, "first": 70, "votes": 1, "source": "massgis 2025 outline"}) + "\n")  # fmt: skip
            k[pid] += 1
            n += 1
            towns[town] += 1
    print(n, "pointers", dict(towns), "| left out", dict(skipped))


if __name__ == "__main__":
    main(*sys.argv[1:])
