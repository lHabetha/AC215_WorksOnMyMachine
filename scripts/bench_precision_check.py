"""How much the two blind spots of the benchmark's precision matter, over stored bench runs ($0, local only).

    uv run python scripts/bench_precision_check.py bench-runs/<run> [bench-runs/<run> ...]

Precision (earthgrep_agents.v2.evals.quality) counts a shown place as a hit when its CENTRE lies within match_m of a
truth object, and the truth is OSM, so it is a lower bound. For every row that kept its events this rescores the row
(asserting it reproduces the stored hits), then for each shown place that missed reports:
- the distance from its centre to the nearest truth object (near-miss or somewhere else),
- whether its own outline, widened by match_m, touches a truth object (a miss only because of the centre rule),
- the Haiku label it carried (yes on a miss = a place where an OSM gap is plausible; not verified).
Results and how to read them: docs/agent/benchmark.md.
"""

import argparse
import collections
import json
import math
import sys
from pathlib import Path

from shapely.geometry import shape

sys.path.insert(0, str(Path(__file__).parent))
import bench_queries as bq

from earthgrep_agents.v2.evals import quality as qm

TRUTH_DIR = Path(__file__).with_name("truth")
M_PER_DEG = 111_320.0  # metres per degree of longitude at the equator, to widen outlines by match_m


def band(d: float) -> str:
    return "<=500 m" if d <= 500 else "<=2 km" if d <= 2000 else ">2 km"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+", help="bench run directories (with results.jsonl)")
    runs = ap.parse_args().runs
    per_q: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
    total: collections.Counter[str] = collections.Counter()
    rows = skipped = 0
    for run in runs:
        for line in Path(run, "results.jsonl").read_text().splitlines():
            row = json.loads(line)
            if not row.get("events") or row["name"] not in bq.TRUTH:
                skipped += 1
                continue
            rows += 1
            name, spec = row["name"], bq.TRUTH[row["name"]]
            truth = qm.load_truth(TRUTH_DIR / f"{name}.geojson.gz")
            q = qm.score(row["events"], truth, spec)
            assert (q.shown, q.hits) == (row["shown"], row["hits"]), f"{run} {name} #{row['repeat']}: rescore differs"
            outlines = [shape(f["geometry"]) for f in truth]
            shown, _, _ = qm.shown_places(row["events"])
            for p in shown:
                c = per_q[name]
                c["shown"] += 1
                d = min(qm.dist_m(p["lon"], p["lat"], f["geometry"]) for f in truth)
                if d <= spec.match_m:
                    c["hit"] += 1
                    continue
                c["miss"] += 1
                c[f"miss {band(d)}"] += 1
                if p.get("geometry"):
                    widen = spec.match_m / (M_PER_DEG * math.cos(math.radians(p["lat"])))
                    mine = shape(p["geometry"]).buffer(widen)
                    c["outline touches"] += any(mine.intersects(o) for o in outlines)
                c["haiku yes"] += p.get("label") in qm.YES_LABELS or (
                    p.get("label") is None and float(p.get("check_score") or 0) >= 0.5
                )
    for c in per_q.values():
        total.update(c)
    cols = ["shown", "hit", "miss", "outline touches", "haiku yes", "miss <=500 m", "miss <=2 km", "miss >2 km"]
    print(f"{rows} rows with events ({skipped} skipped: no events or not a bench_queries prompt)\n")
    print(f"{'query':<18}" + "".join(f"{k:>16}" for k in cols))
    for name, c in [*sorted(per_q.items()), ("TOTAL", total)]:
        print(f"{name:<18}" + "".join(f"{c[k]:>16}" for k in cols))
    if total["shown"]:
        p0 = total["hit"] / total["shown"]
        p1 = (total["hit"] + total["outline touches"]) / total["shown"]
        print(f"\npooled precision {p0:.3f}; {p1:.3f} if misses whose outline touches truth counted")
    return 0


if __name__ == "__main__":
    sys.exit(main())
