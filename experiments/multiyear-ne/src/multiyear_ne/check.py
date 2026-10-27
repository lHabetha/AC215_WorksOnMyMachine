"""Step 1 of the plan: every region has the same cell ids in every year, and as many as its manifest says.

    uv run python -m multiyear_ne.check [--regions US-RI ...]

Writes $EG_WORK/check-<run_id>.json; exits 1 on any mismatch (nothing downstream may join years before this passes).
"""

import argparse
import json
import sys
import time

import numpy as np

from earthgrep.runlog import get_logger, run
from multiyear_ne.layers import NE, SEED_REGIONS, WORK, YEARS, Shard, manifest

log = get_logger("multiyear-ne")


def check_region(region: str) -> dict:
    ref: np.ndarray | None = None
    rows = []
    for year in YEARS:
        ids = np.sort(Shard(year, region).ids())
        expected = manifest(year)["regions"][region]["cells"]
        unique = bool(ids.size < 2 or (np.diff(ids) > 0).all())
        same = bool(ref is None or np.array_equal(ids, ref))
        ref = ids if ref is None else ref
        rows.append(
            {"year": year, "cells": int(ids.size), "manifest": expected, "unique": unique, "same_as_2017": same}
        )
    ok = all(r["cells"] == r["manifest"] and r["unique"] and r["same_as_2017"] for r in rows)
    return {"region": region, "ok": ok, "years": rows}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--regions", nargs="+", default=[*NE, *SEED_REGIONS])
    args = p.parse_args()
    with run() as run_id:
        out = []
        for region in args.regions:
            t0 = time.time()
            r = check_region(region)
            log.info("checked", extra={"region": region, "ok": r["ok"], "s": round(time.time() - t0, 1)})
            out.append(r)
        WORK.mkdir(parents=True, exist_ok=True)
        path = WORK / f"check-{run_id}.json"
        path.write_text(json.dumps({"run_id": run_id, "regions": out}, indent=1))
        for r in out:
            print(f"{r['region']:7s} {'ok' if r['ok'] else 'MISMATCH'} {r['years'][0]['cells']:>12,d} cells")
        print(path)
        sys.exit(0 if all(r["ok"] for r in out) else 1)


if __name__ == "__main__":
    main()
