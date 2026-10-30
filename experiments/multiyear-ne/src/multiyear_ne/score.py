"""Plan §4 steps 1-3: a fixed held-out seed set -> query vector q -> q · v for every New England cell in every year.

    uv run python -m multiyear_ne.score [--draw 0] [--n-seeds 30] [--q-year 2024]

Seeds (plan §6.2): USPVDB facilities in NY, NJ, PA that operated before 2017 (so they are solar in every layer) and
cover at least 1 ha; `--draw` picks the random sample. q = unit mean over seeds of each seed's unit mean cell vector
in --q-year, the agent's seed_vector rule. Every score uses earthgrep.aef.decode (de-quantise, L2-normalise), so it
is the cosine the search service ranks by.

Output in $EG_WORK/<run_id>/:
  scores/<REGION>.ids.npy      uint64 [n], sorted (the same ids every year, asserted)
  scores/<REGION>.scores.npy   float32 [9, n], row i = year 2017 + i
  seeds.json                   the seeds, q, and each seed's per-year mean score and cell scores (calibration)
"""

import argparse
import json
import subprocess
import time
from pathlib import Path

import numpy as np

from earthgrep.aef import DIM, decode
from earthgrep.runlog import get_logger, run
from multiyear_ne.layers import NE, SEED_REGIONS, WORK, YEARS, Shard
from multiyear_ne.truth import STATES_SEED, footprints

log = get_logger("multiyear-ne")
CHUNK = 1 << 22  # cells decoded per matrix product (4 M x 64 float32 = 1 GB)


def unit(v: np.ndarray) -> np.ndarray:
    return v / np.linalg.norm(v)


def score_int8(v: np.ndarray, q: np.ndarray) -> np.ndarray:
    out = np.empty(len(v), dtype=np.float32)
    for i in range(0, len(v), CHUNK):
        out[i : i + CHUNK] = decode(v[i : i + CHUNK]) @ q
    return out


def region_scores(shard: Shard, q: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(ids sorted, scores in the same order) of one region and year, scored block by block from the memmap."""
    ids = shard.ids()
    s = np.empty(shard.n, dtype=np.float32)
    pos, buf, start = 0, [], 0
    for off, n in shard.blocks:
        buf.append(shard.raw[off : off + n * DIM].view(np.int8).reshape(n, DIM))
        pos += n
        if pos - start >= CHUNK:
            s[start:pos] = score_int8(np.concatenate(buf), q)
            buf, start = [], pos
    if buf:
        s[start:pos] = score_int8(np.concatenate(buf), q)
    order = np.argsort(ids)
    return ids[order], s[order]


def pick_seeds(draw: int, n: int) -> list[dict]:
    g = footprints("uspvdb", STATES_SEED)
    g = g[(g["year"] < 2017) & (g["area_ha"] >= 1.0)].sort_values("facility_id")
    rng = np.random.default_rng(draw)
    pick = g.iloc[np.sort(rng.choice(len(g), size=min(n, len(g)), replace=False))]
    return [
        {
            "facility_id": str(r.facility_id),
            "state": r.state,
            "year": int(r.year),
            "area_ha": float(r.area_ha),
            "cells": r.cells,
        }
        for r in pick.itertuples()
    ]


def seed_vectors(seeds: list[dict]) -> dict[int, list[np.ndarray]]:
    """Per year, per seed: the decoded vectors of its cells that the index holds."""
    by_region: dict[str, np.ndarray] = {}
    for s in seeds:
        r = f"US-{s['state']}"
        by_region[r] = np.concatenate([by_region.get(r, np.empty(0, np.uint64)), s["cells"]])
    out: dict[int, list[np.ndarray]] = {}
    for year in YEARS:
        t0 = time.time()
        got_ids, got_vecs = [], []
        for region in SEED_REGIONS:
            if region in by_region:
                i, v = Shard(year, region).gather(by_region[region])
                got_ids.append(i)
                got_vecs.append(v)
        ids, vecs = np.concatenate(got_ids), decode(np.concatenate(got_vecs))
        out[year] = [vecs[np.isin(ids, s["cells"])] for s in seeds]
        log.info("seed cells read", extra={"year": year, "cells": len(ids), "s": round(time.time() - t0, 1)})
    return out


def git_commit() -> str:
    try:
        here = Path(__file__).parent
        return subprocess.run(
            ["git", "-C", str(here), "rev-parse", "HEAD"], capture_output=True, text=True
        ).stdout.strip()
    except OSError:
        return "unknown"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--draw", type=int, default=0)
    p.add_argument("--n-seeds", type=int, default=30)
    p.add_argument("--q-year", type=int, default=2024)
    p.add_argument("--regions", nargs="+", default=list(NE))
    args = p.parse_args()
    with run() as run_id:
        out = WORK / run_id
        (out / "scores").mkdir(parents=True, exist_ok=True)
        seeds = pick_seeds(args.draw, args.n_seeds)
        sv = seed_vectors(seeds)
        kept = [i for i, v in enumerate(sv[args.q_year]) if len(v)]
        q = unit(np.mean([unit(sv[args.q_year][i].mean(axis=0)) for i in kept], axis=0)).astype(np.float32)
        calib = {
            str(y): {
                "seed_mean": [float((v @ q).mean()) if len(v) else None for v in sv[y]],
                "cell_scores": [float(x) for v in sv[y] for x in (v @ q)],
            }
            for y in YEARS
        }
        meta = {
            "run_id": run_id,
            "git_commit": git_commit(),
            "args": vars(args),
            "q": q.tolist(),
            "seeds": [{k: v for k, v in s.items() if k != "cells"} | {"n_cells": len(s["cells"])} for s in seeds],
            "seeds_used_for_q": len(kept),
            "calibration": calib,
        }
        (out / "seeds.json").write_text(json.dumps(meta))
        log.info("query vector", extra={"seeds": len(seeds), "used": len(kept), "q_year": args.q_year})
        for region in args.regions:
            ref, rows = None, []
            for year in YEARS:
                t0 = time.time()
                ids, s = region_scores(Shard(year, region), q)
                if ref is None:
                    ref = ids
                elif not np.array_equal(ids, ref):
                    raise SystemExit(f"{region} {year}: cell ids differ from 2017; run multiyear_ne.check")
                rows.append(s)
                log.info(
                    "scored", extra={"region": region, "year": year, "cells": len(s), "s": round(time.time() - t0, 1)}
                )
            np.save(out / "scores" / f"{region}.ids.npy", ref)
            np.save(out / "scores" / f"{region}.scores.npy", np.stack(rows))
        print(out)


if __name__ == "__main__":
    main()
