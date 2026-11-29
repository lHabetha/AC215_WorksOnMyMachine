"""Checked candidates -> results.jsonl, one line per property (the input of build_release.py).

    python assemble.py --base DIR --photos photos-*.jsonl --first first-look.jsonl --verify v1.jsonl [--verify2 v2.jsonl]
        --model calibration.json --out results.jsonl [--likely 0.6] [--possible 0.2]

- A property is `none` only when every one of its views got an answer in the first look and every pointer in
  --pointers had its close-up check. Otherwise `not_checked`.
- Probability from calibrate.py. `likely` from --likely, `possible` from --possible; below that it is not shown.
- Outlines become ground shapes: their size is measured there, and shapes of the same group that overlap (also across
  views) are one finding (the surest stays). A shape that lies mostly off the parcel is capped at `possible`, and
  a shape with 15 to 50 % off the parcel says that it crosses the lot line.
- Sizes are rounded to what they are worth, with a range from the size errors measured on the dev half.
"""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

import geopandas as gpd
import numpy as np
from eval.score import GROUP
from pyproj import Transformer
from shapely.geometry import box

from calibrate import features, ground, probability

MIN_SQFT = {"addition": 40, "deck": 80, "outbuilding": 60, "paving": 300, "pool": 60, "solar": 60}
NO_SIZE = {"site_work", "demolition", "other"}  # not a size that matters for the value
LABEL = {"new_building": "New building", "addition": "Addition", "outbuilding": "Outbuilding", "pool": "Pool",
         "deck": "Deck, porch or patio", "solar": "Solar panels", "paving": "Driveway or paving", "dock": "Dock",
         "demolition": "Building removed", "site_work": "Construction under way", "other": "Other change"}  # fmt: skip
ORDER = {k: i for i, k in enumerate(["new_building", "addition", "pool", "outbuilding", "deck", "site_work",
                                     "demolition", "dock", "solar", "paving", "other"])}  # fmt: skip


def nice(sqft: float) -> int:
    step = 10 if sqft < 300 else 25 if sqft < 1000 else 50 if sqft < 3000 else 100
    return int(round(sqft / step) * step)


def sentence(text: str) -> str:
    s = " ".join((text or "").split()).strip()
    s = s[:220].rstrip()
    return s if s.endswith((".", "!", "?")) else s + "."


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", type=Path, required=True)
    ap.add_argument("--photos", type=Path, nargs="+", required=True)
    ap.add_argument("--first", type=Path, nargs="+", required=True)
    ap.add_argument("--verify", type=Path, nargs="+", required=True)
    ap.add_argument("--verify2", type=Path, nargs="*", default=[])
    ap.add_argument("--pointers", type=Path, nargs="*", default=[],
                    help="candidate files: a property with a first-look pointer that had no close-up check is not `none`")
    ap.add_argument("--model", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--method", required=True)
    ap.add_argument("--method-spot", default="Only new building outlines were checked here, not the whole property")
    ap.add_argument("--likely", type=float, default=0.6)
    ap.add_argument("--possible", type=float, default=0.2)
    a = ap.parse_args()
    model = json.loads(a.model.read_text())
    err = model.get("size_range", [0.7, 1.4])
    views: dict[str, dict[int, dict]] = defaultdict(dict)
    for f in a.photos:
        for r in map(json.loads, open(f)):
            views[r["parcel_id"]][r["view"]] = r
    answered = {(r["parcel_id"], r["view"]) for f in a.first for r in map(json.loads, open(f)) if r.get("answer")}
    second = {r["id"]: r for f in a.verify2 for r in map(json.loads, open(f))}
    checks: dict[str, list[dict]] = defaultdict(list)
    for f in a.verify:
        for r in map(json.loads, open(f)):
            checks[r["cand"]["parcel_id"]].append(r)
    checked_ids = {r["id"] for rs in checks.values() for r in rs}
    unchecked: Counter = Counter()
    for f in a.pointers:
        for r in map(json.loads, open(f)):
            unchecked[r["parcel_id"]] += r["id"] not in checked_ids
    parcels = gpd.read_parquet(a.base / "parcels.parquet").set_index("LOC_ID").geometry
    to_wgs = Transformer.from_crs("EPSG:6348", "EPSG:4326", always_xy=True)
    stats: Counter = Counter()
    with open(a.out, "w") as out:
        for pid, vs in sorted(views.items()):
            geom = parcels.loc[pid]
            found = []
            for v in checks.get(pid, []):
                g = ground(v["answer"], v["bounds"])
                inside = g.intersection(geom).area / g.area if g is not None else None
                p = probability(model, features(v, second.get(v["id"]), inside if "outside" in model.get("use", []) else None))
                best = second.get(v["id"], v)["answer"] if second.get(v["id"]) else v["answer"]
                src = second.get(v["id"]) or v
                g2 = ground(best, src["bounds"]) or g
                if g2 is not None:
                    inside = g2.intersection(geom).area / g2.area
                    if inside < 0.5:
                        p = min(p * 0.4, a.likely - 0.01)
                if p < a.possible:
                    stats["below the line"] += 1
                    continue
                kind = best["kind"]
                sqft = g2.area * 10.7639 if g2 is not None else None
                if sqft is not None and sqft < 0.6 * MIN_SQFT.get(kind, 0):
                    stats["too small"] += 1
                    continue
                found.append({"p": p, "kind": kind, "g": g2, "sqft": sqft, "inside": inside, "ans": best, "v": v})
            kept: list[dict] = []
            for f in sorted(found, key=lambda f: -f["p"]):
                dup = False
                for q in kept:
                    if GROUP.get(q["kind"], q["kind"]) != GROUP.get(f["kind"], f["kind"]) and q["kind"] != f["kind"]:
                        continue
                    if q["g"] is not None and f["g"] is not None:
                        i = q["g"].intersection(f["g"]).area
                        dup |= i > 0.3 * min(q["g"].area, f["g"].area)
                        dup |= q["kind"] == f["kind"] and q["g"].distance(f["g"]) < 1.0
                    else:
                        dup |= q["kind"] == f["kind"]
                if dup:
                    stats["double"] += 1
                else:
                    kept.append(f)
            rows = []
            for f in kept:
                level = "likely" if f["p"] >= a.likely else "possible"
                s = sentence(f["ans"]["summary"])
                row = {"kind": f["kind"], "label": (f["ans"]["label"] or LABEL[f["kind"]]).strip()[:40], "level": level,
                       "confidence": round(f["p"], 3)}  # fmt: skip
                view, shape = f["v"]["cand"]["view"], None
                if f["g"] is not None:
                    c = f["g"].centroid
                    fits = [k for k, x in vs.items() if box(x["west"], x["south"], x["east"], x["north"]).contains(c)]
                    view = view if view in fits else (fits[0] if fits else min(vs))
                    x = vs[view]
                    wd, ht = x["east"] - x["west"], x["north"] - x["south"]
                    frame = box(x["west"], x["south"], x["east"], x["north"])
                    gs = f["g"].simplify(0.1).intersection(frame)
                    if gs.geom_type == "Polygon" and not gs.is_empty:
                        shape = [[round((px - x["west"]) / wd, 5), round((x["north"] - py) / ht, 5)]
                                 for px, py in list(gs.exterior.coords)[:-1]]  # fmt: skip
                    lon, lat = to_wgs.transform(c.x, c.y)
                    row |= {"lon": round(lon, 7), "lat": round(lat, 7)}
                    if f["kind"] not in NO_SIZE:
                        n = nice(f["sqft"])
                        if any(v <= 8 or v >= 992 for p in f["ans"]["outline"] for v in p):
                            # it runs out of the close-up: the traced part is a lower limit
                            row |= {"area_sqft": n, "area_low": nice(n * err[0]), "area_high": None}
                            s = f"{s[:-1]}, at least about {n:,} sq ft."
                            stats["size is a lower limit"] += 1
                        else:
                            row |= {"area_sqft": n, "area_low": nice(n * err[0]), "area_high": nice(n * err[1])}
                            s = f"{s[:-1]}, about {n:,} sq ft."
                    if f["inside"] is not None and f["inside"] < 0.85:
                        s += " It crosses the lot line, so check which lot it belongs to."
                        stats["crosses the line"] += 1
                if view not in vs:
                    view = min(vs)
                rows.append({**row, "view": view, "shape": shape, "summary": s})
            rows.sort(key=lambda r: (r["level"] != "likely", ORDER[r["kind"]], -r["confidence"]))
            likely = [r for r in rows if r["level"] == "likely"]
            if likely:
                status, conf = "changed", max(r["confidence"] for r in likely)
                text = " ".join(r["summary"] for r in likely[:2])
                if len(likely) > 2:
                    text += f" And {len(likely) - 2} more."
            elif rows:
                status, conf = "unsure", max(r["confidence"] for r in rows)
                top = max(rows, key=lambda r: r["confidence"])
                text = "Possible change, not certain: " + top["summary"][0].lower() + top["summary"][1:]
            elif unchecked[pid]:
                # A pointer of the first look is still open. On the dev half "no change" was right for only 77 % of
                # these properties (94 % of the others), so nothing is claimed until the close-up check has run.
                status, text, conf = "not_checked", "Not checked yet.", 0.0
                stats["open pointer, so not checked"] += 1
            elif all((pid, v) in answered for v in vs):
                status, text = "none", "No visible change."
                worst = max([probability(model, features(v, second.get(v["id"]))) for v in checks.get(pid, [])], default=0)
                conf = round(float(np.clip(model.get("none_right", 0.9) - worst * 0.5, 0.5, 0.99)), 3)
            else:
                status, text, conf = "not_checked", "Not checked yet.", 0.0
            # What was looked at: the whole property, or only the spot of a building that MassGIS drew from its 2025 photo
            whole = all((pid, v) in answered for v in vs)
            method = a.method if whole or status == "not_checked" else a.method_spot
            stats["found on a spot check only"] += status in ("changed", "unsure") and not whole
            stats[status] += 1
            stats.update("kind " + r["kind"] for r in rows if r["level"] == "likely")
            out.write(json.dumps({"parcel_id": pid, "status": status, "summary": text, "confidence": conf,
                                  "method": method, "findings": rows}) + "\n")  # fmt: skip
    print(dict(stats))


if __name__ == "__main__":
    main()
