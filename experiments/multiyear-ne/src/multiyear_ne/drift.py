"""How much does a cell's vector change from one year to another? Cosine of the same cell in two years, for every
cell of a region, joined by cell id.

    uv run python -m multiyear_ne.drift [--regions US-RI NL ...]

Pairs: consecutive years (2017→2018 … 2024→2025) and every year against 2025. Per region and pair it stores a
histogram of the cosine (bins of 0.0005 over [-1, 1]), the share of cells whose int8 vectors are byte-identical, and
the mean, so any "unchanged" threshold can be read off later without re-reading the layers. Cosines use
earthgrep.aef.decode (de-quantise, L2-normalise), the similarity the search service ranks by.
Writes $EG_WORK/drift-<run_id>.json.
"""

import argparse
import json
import time

import numpy as np

from earthgrep.aef import decode
from earthgrep.runlog import get_logger, run
from multiyear_ne.layers import NE, WORK, YEARS, Shard

log = get_logger("multiyear-ne")
EDGES = np.linspace(-1.0, 1.0, 4001)
CHUNK = 1 << 21


def cosines(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    out = np.empty(len(a), dtype=np.float32)
    for i in range(0, len(a), CHUNK):
        out[i : i + CHUNK] = np.einsum("ij,ij->i", decode(a[i : i + CHUNK]), decode(b[i : i + CHUNK]))
    return out


def summarise(a: np.ndarray, b: np.ndarray) -> dict:
    c = cosines(a, b)
    hist, _ = np.histogram(np.clip(c, -1, 1), bins=EDGES)
    return {
        "n": len(c),
        "identical": int((a == b).all(axis=1).sum()),
        "mean": float(c.mean()),
        "pct": {
            str(p): float(x)
            for p, x in zip(
                (1, 5, 10, 25, 50, 75, 90, 95, 99), np.percentile(c, (1, 5, 10, 25, 50, 75, 90, 95, 99)), strict=True
            )
        },
        "hist": hist.tolist(),
    }


def region_drift(region: str) -> dict:
    last = YEARS[-1]
    ref_ids, ref = Shard(last, region).sorted()
    prev: np.ndarray | None = None
    out: dict = {"consecutive": {}, "vs_last": {}}
    for year in YEARS:
        t0 = time.time()
        ids, v = (ref_ids, ref) if year == last else Shard(year, region).sorted()
        if not np.array_equal(ids, ref_ids):
            raise SystemExit(f"{region} {year}: cell ids differ from {last}; run multiyear_ne.check")
        if prev is not None:
            out["consecutive"][f"{year - 1}-{year}"] = summarise(prev, v)
        if year != last:
            out["vs_last"][f"{year}-{last}"] = summarise(v, ref)
        prev = v
        log.info("drift", extra={"region": region, "year": year, "cells": len(ids), "s": round(time.time() - t0, 1)})
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--regions", nargs="+", default=[*NE, "NL"])
    args = p.parse_args()
    with run() as run_id:
        res = {"run_id": run_id, "edges": [float(EDGES[0]), float(EDGES[-1]), len(EDGES) - 1], "regions": {}}
        for region in args.regions:
            res["regions"][region] = region_drift(region)
            WORK.mkdir(parents=True, exist_ok=True)
            (WORK / f"drift-{run_id}.json").write_text(json.dumps(res))
        print(WORK / f"drift-{run_id}.json")


if __name__ == "__main__":
    main()
