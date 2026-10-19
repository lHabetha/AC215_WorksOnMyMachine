"""Step 4a: exact top-N of every query over the subset at 10 m, all queries in ONE pass (bench40m.exact).

    python -m c10.exactstep --seeds ~/repo/experiments/bench-40m/seeds/seeds-v2-queries.json

The query set is seeds-v2 (38 queries); a seed whose 10 m cell is masked or outside the subset is dropped from its
queries (recorded), and a query left without seeds is dropped (bench40m.exact refuses masked seeds).
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

from c10.assign import layer_and_subset
from c10.common import DATA, log, upload, write_json

TOP_N = 20_000


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--seeds", type=Path, required=True)
    p.add_argument("--workers", type=int, default=64)
    args = p.parse_args()
    from earthgrep_index.layerview import split_ids

    layer, plan = layer_and_subset()
    seeds = json.loads(args.seeds.read_text())
    dropped = []
    keep = set()
    for s in seeds["seeds"]:
        try:
            t, o = split_ids(np.array([layer.locate(s["lat"], s["lon"])]))
        except ValueError:
            dropped.append({"seed_id": s["seed_id"], "why": "outside the subset"})
            continue
        if layer.vectors(int(t[0]))[int(o[0]), 0] == -128:
            dropped.append({"seed_id": s["seed_id"], "why": "masked at 10 m"})
            continue
        keep.add(s["seed_id"])
    queries = []
    for q in seeds["queries"]:
        ids = [i for i in q["seed_ids"] if i in keep]
        if ids:
            queries.append(q | {"seed_ids": ids, "seeds_dropped": len(q["seed_ids"]) - len(ids)})
    filtered = seeds | {"seeds": [s for s in seeds["seeds"] if s["seed_id"] in keep], "queries": queries}
    path = DATA / "seeds-10m.json"
    write_json(path, filtered)
    log("seeds", kept=len(keep), dropped=dropped, queries=len(queries))
    cmd = [sys.executable, "-m", "bench40m.exact", "--seeds", str(path), "--data-dir", "/mnt/data", "--level", "10",
           "--top-n", str(TOP_N), "--workers", str(args.workers), "--tiles", *plan["tiles"]]
    r = subprocess.run(cmd, check=True, capture_output=True, text=True)
    sys.stderr.write(r.stderr[-5000:])
    last = json.loads([line for line in r.stdout.splitlines() if line.startswith("{")][-1])
    run_dir = Path("/mnt/data/runs") / last["run_id"]
    res = {"run_id": last["run_id"], "exact": str(run_dir / "exact.npz"), "summary": last, "dropped_seeds": dropped,
           "queries": len(queries), "top_n": TOP_N}
    write_json(DATA / "exact.json", res)
    for f in ("exact.npz", "exact-summary.json", "run.json"):
        upload(run_dir / f, f"exact/{f}")
    upload(path, "exact/seeds-10m.json")
    log("done", **last)


if __name__ == "__main__":
    main()
