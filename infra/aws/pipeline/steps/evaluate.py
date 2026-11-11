"""Step 4, Evaluate: how well do the trained centroids describe cells the training never saw?

Inputs: the model (model.tar.gz from TrainKMeans) and the held-out cells (holdout.npy from GetData). Output:
evaluation.json, read by the pipeline's QualityGate (`mean_cosine`) and attached to the registered model as its
metrics. The production index at k = 65,536 reaches 0.967 on its training sample (docs/ms2/index-build.md).
"""

from __future__ import annotations

import argparse
import json
import tarfile
from pathlib import Path

import numpy as np

from aefio import log, nearest, unit_rows, write_json


def evaluate(cents: np.ndarray, holdout: np.ndarray) -> dict:
    x = unit_rows(holdout)
    idx, cos = nearest(x, cents)
    used = np.bincount(idx, minlength=len(cents))
    return {
        "mean_cosine": float(cos.astype(np.float64).mean()),
        "p05_cosine": float(np.percentile(cos, 5)),
        "median_cosine": float(np.median(cos)),
        "share_above_0_9": float((cos >= 0.9).mean()),
        "clusters_used_share": float((used > 0).mean()),
        "largest_cluster_share": float(used.max() / len(x)),
        "holdout_cells": len(x),
    }


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--model", type=Path, default=Path("/opt/ml/processing/input/model"))
    p.add_argument("--data", type=Path, default=Path("/opt/ml/processing/input/data"))
    p.add_argument("--out", type=Path, default=Path("/opt/ml/processing/output/evaluation"))
    a = p.parse_args(argv)
    tar = a.model / "model.tar.gz"
    if tar.exists():
        with tarfile.open(tar) as t:
            t.extractall(a.model)
    model = json.loads((a.model / "model.json").read_text())
    cents = np.load(a.model / "centroids.npy")
    holdout = np.load(a.data / "holdout.npy")
    res = evaluate(cents, holdout)
    report = {
        **res,
        "year": model["year"],
        "region": model["region"],
        "k": model["k"],
        "train_objective": model["objective"],
        "wandb_url": model.get("wandb_url"),
    }
    write_json(a.out / "evaluation.json", report)
    log("evaluation", **report)


if __name__ == "__main__":
    main()
