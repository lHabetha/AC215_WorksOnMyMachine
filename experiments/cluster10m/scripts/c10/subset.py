"""Step 3a: the assignment subset (seed tiles + evenly spread tiles, as many as the disk allows), read at 10 m.

    python -m c10.subset --seeds ~/repo/experiments/bench-40m/seeds/seeds-v2-queries.json [--max-tiles N]

Tiles: first every tile holding a seed of the query set, then tiles spread evenly over the CONUS list (sorted by UTM
zone, so the spread runs west to east), as many as fit in DISK_FRACTION of the array after the reserve. Bytes per
tile = the 10 m layer file (8192 x 8192 x 64) + PER_CELL bytes per valid cell (assignments, offsets, cluster order,
one cluster-ordered copy), valid cells estimated from the l320 layer (x 1024; an l320 cell is valid when any of its
10 m cells is, so this over-estimates and errs on the safe side). Read with earthgrep_ingest (level 10 = native
resolution) into /mnt/data/layers/2024/l10.
"""

import argparse
import json
import shutil
import time
from pathlib import Path

import numpy as np

from c10.common import DATA, YEAR, conus_tiles, log, write_json

DISK_FRACTION = 0.8  # keep 20 % of the array free
RESERVE = 80e9  # sample, logs, exact shards, slack
PER_CELL = 100  # bytes per valid 10 m cell beyond the layer file
TILE_BYTES = 8192 * 8192 * 64
LAYERS = Path("/mnt/data/layers")


def spread(candidates: list[int], m: int) -> list[int]:
    """m indices spread evenly over the candidate list."""
    if m <= 0:
        return []
    pick = np.unique(np.linspace(0, len(candidates) - 1, m).round().astype(int))
    return [candidates[i] for i in pick]


def choose(est: np.ndarray, seed_tiles: list[int], budget: float, every: int, max_tiles: int | None) -> list[int]:
    """Seed tiles, then evenly spread others (at most every `every`-th tile's worth), within the byte budget."""
    if max_tiles is not None:  # smoke runs: fewer tiles than there are seed tiles
        seed_tiles = seed_tiles[:max_tiles]
    others = [i for i in range(len(est)) if i not in set(seed_tiles)]
    m = len(range(0, len(est), every))
    if max_tiles is not None:
        m = min(m, max_tiles - len(seed_tiles))
    while m > 0 and est[seed_tiles].sum() + est[spread(others, m)].sum() > budget:
        m -= 1
    return sorted(set(seed_tiles) | set(spread(others, m)))


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--seeds", type=Path, required=True)
    p.add_argument("--every", type=int, default=6)
    p.add_argument("--max-tiles", type=int)
    p.add_argument("--workers", type=int, default=32)
    args = p.parse_args()
    from earthgrep_index.layerview import LayerView, split_ids
    from earthgrep_ingest.run import ingest

    tiles = conus_tiles()
    l320 = LayerView(LAYERS / str(YEAR) / "l320")
    by_id = {t.tile_id: i for i, t in enumerate(tiles)}
    valid320 = np.zeros(len(tiles))
    for meta in l320.tiles:
        if meta.tile_id in by_id:
            valid320[by_id[meta.tile_id]] = meta.valid_cells
    est = TILE_BYTES + valid320 * 1024 * PER_CELL
    seeds = json.loads(args.seeds.read_text())["seeds"]
    seed_tiles = set()
    for s in seeds:
        t, _ = split_ids(np.array([l320.locate(s["lat"], s["lon"])]))
        seed_tiles.add(by_id[l320.tiles[int(t[0])].tile_id])
    du = shutil.disk_usage("/mnt/data")
    budget = DISK_FRACTION * du.total - (du.total - du.free) - RESERVE
    chosen = choose(est, sorted(seed_tiles), budget, args.every, args.max_tiles)
    plan = {
        "tiles": [tiles[i].tile_id for i in chosen],
        "zones": [tiles[i].zone for i in chosen],
        "conus_index": chosen,
        "seed_tiles": sorted(tiles[i].tile_id for i in seed_tiles),
        "budget_bytes": int(budget),
        "estimated_bytes": int(est[chosen].sum()),
        "estimated_valid_cells": int(valid320[chosen].sum() * 1024),
        "conus_estimated_valid_cells": int(valid320.sum() * 1024),
    }
    write_json(DATA / "subset.json", plan)
    log("subset", n=len(chosen), seeds=len(seed_tiles), est_tb=round(plan["estimated_bytes"] / 1e12, 2))
    t0 = time.time()
    stats = ingest([tiles[i] for i in chosen], YEAR, [10], lambda y, lv: LAYERS / str(y) / f"l{lv}", args.workers)
    s = time.time() - t0
    layer = LayerView(LAYERS / str(YEAR) / "l10", plan["tiles"])
    if len(layer.tiles) != len(chosen):
        raise RuntimeError(f"{len(chosen) - len(layer.tiles)} tiles missing after ingest: {stats}")
    res = plan | {
        "ingest": stats,
        "ingest_s": round(s, 1),
        "n_valid": layer.n_valid,
        "read_decoded_gb_per_s": round(stats["done"] * TILE_BYTES / s / 1e9, 3) if stats["done"] else None,
        "read_cells_per_s": round(stats["done"] * 8192 * 8192 / s) if stats["done"] else None,
        "workers": args.workers,
    }
    write_json(DATA / "subset.json", res)
    log("done", n=len(chosen), n_valid=layer.n_valid, s=round(s), gbps=res["read_decoded_gb_per_s"])


if __name__ == "__main__":
    main()
