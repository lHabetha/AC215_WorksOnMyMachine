"""Step 2, ValidateData: check what GetData wrote before any training money is spent.

Every check is cheap and has a fixed threshold. The step writes validation.json either way and exits non-zero when a
check fails, which stops the pipeline at this step (SageMaker marks it Failed; CloudWatch has the reason).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

from aefio import DIM, MASKED, dequantise, log, write_json

NL_AREA_KM2 = 37_026  # netherlands.geojson (Natural Earth 1:50m land), measured in EPSG:28992


def checks(meta: dict, train: np.ndarray, holdout: np.ndarray, min_cells: int, sample: int, seed: int) -> dict:
    rng = np.random.default_rng(seed)
    s = train[rng.choice(len(train), min(sample, len(train)), replace=False)] if len(train) else train
    norms = np.linalg.norm(dequantise(s), axis=1) if len(s) else np.empty(0)
    cell_km2 = (meta["level_m"] / 1000) ** 2
    coverage = meta["cells"] * cell_km2 / NL_AREA_KM2
    out = {
        "shape_and_type": {
            "ok": train.ndim == 2 and train.shape[1] == DIM and train.dtype == np.int8 and holdout.dtype == np.int8,
            "value": f"{train.shape} {train.dtype}",
        },
        "enough_cells": {"ok": len(train) >= min_cells, "value": len(train), "min": min_cells},
        "holdout": {"ok": len(holdout) >= 10_000, "value": len(holdout), "min": 10_000},
        "counts_match_meta": {
            "ok": len(train) == meta["train_cells"] and len(holdout) == meta["holdout_cells"],
            "value": [len(train), len(holdout)],
        },
        # the README's vectors are unit length; quantisation moves the norm by well under 1 %
        "unit_length": {
            "ok": bool(len(norms)) and float(np.mean(np.abs(norms - 1) < 0.05)) >= 0.999,
            "value": float(np.mean(np.abs(norms - 1) < 0.05)) if len(norms) else None,
            "min": 0.999,
        },
        "no_masked_rows": {"ok": not bool((s == MASKED).any()), "value": int((s == MASKED).any(1).sum())},
        "not_constant": {"ok": len(np.unique(s, axis=0)) >= 0.5 * len(s), "value": len(np.unique(s, axis=0))},
        "year_in_index": {"ok": meta["year"] <= meta["newest_year_in_index"], "value": meta["year"]},
    }
    if meta.get("scope", "nl") == "nl":
        # cells x cell area against the outline's land area: catches missing tiles or a wrong level
        out["covers_the_netherlands"] = {"ok": 0.8 <= coverage <= 1.3, "value": round(coverage, 3), "range": [0.8, 1.3]}
    else:
        # a tile sample: most tiles must give cells (tiles over open water or ice give few or none)
        share = meta["tiles_with_cells"] / max(1, meta["tiles_selected"])
        out["tiles_read"] = {"ok": share >= 0.6, "value": round(share, 3), "min": 0.6}
    return out


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--data", type=Path, default=Path("/opt/ml/processing/input/data"))
    p.add_argument("--out", type=Path, default=Path("/opt/ml/processing/output/validation"))
    p.add_argument("--min-cells", type=int, default=5_000_000)
    p.add_argument("--sample", type=int, default=200_000)
    p.add_argument("--seed", type=int, default=0)
    a = p.parse_args(argv)
    meta = json.loads((a.data / "meta.json").read_text())
    train = np.load(a.data / "train.npy", mmap_mode="r")
    holdout = np.load(a.data / "holdout.npy", mmap_mode="r")
    res = checks(meta, train, holdout, a.min_cells, a.sample, a.seed)
    failed = [k for k, v in res.items() if not v["ok"]]
    report = {"year": meta["year"], "cells": meta["cells"], "passed": not failed, "failed": failed, "checks": res}
    write_json(a.out / "validation.json", report)
    log("validation", passed=not failed, failed=failed)
    if failed:
        sys.exit(f"data checks failed: {', '.join(failed)}")


if __name__ == "__main__":
    main()
