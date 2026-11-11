"""Step 3, TrainKMeans: spherical k-means on the Netherlands cells, tracked in Weights & Biases.

The same model as the search index (docs/ms2/model.md, src/index/earthgrep_index/clusters/kmeans.py), scaled down:
k = 4,096 instead of 65,536, one country instead of the world, plain numpy instead of FAISS. Each iteration
  1. assigns every training point to its nearest centroid (inner product = cosine for unit vectors),
  2. sets each centroid to the normalised sum of its points (float64),
  3. re-seeds empty clusters with the points that fit their centroid worst,
  4. records the objective = mean cosine of the points to their centroid.
Stops when the objective changes by less than `--tol` (relative) twice in a row, or after `--max-iter`.

Runs as a SageMaker Training Job (AWS's scikit-learn container). Inputs: channel `train` (GetData's output);
output: $SM_MODEL_DIR/centroids.npy (float32 [k, 64], unit rows) and model.json, which SageMaker packs into
model.tar.gz in S3. W&B: the API key comes from Secrets Manager (`--wandb-secret`); without one the job still trains
and logs to CloudWatch only.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import numpy as np

from aefio import DIM, log, nearest, unit_rows, write_json


def wandb_run(a: argparse.Namespace, config: dict) -> object | None:
    """A W&B run, or None when there is no key (the job must not fail on tracking)."""
    key = os.environ.get("WANDB_API_KEY")
    if not key and a.wandb_secret:
        try:
            import boto3

            sm = boto3.client("secretsmanager", region_name=os.environ.get("AWS_REGION", "us-west-2"))
            key = sm.get_secret_value(SecretId=a.wandb_secret)["SecretString"].strip()
        except Exception as e:  # no secret value yet, or no permission: train anyway
            log("wandb off", reason=f"{type(e).__name__}: {e}"[:200])
            return None
    if not key:
        log("wandb off", reason="no API key")
        return None
    try:
        import wandb

        wandb.login(key=key, relogin=True)
        return wandb.init(
            entity=a.wandb_entity or None,
            project=a.wandb_project,
            name=os.environ.get("TRAINING_JOB_NAME") or None,
            job_type="train",
            config=config,
        )
    except Exception as e:  # bad key, not in the team, W&B down: train anyway
        log("wandb off", reason=f"{type(e).__name__}: {e}"[:200])
        return None


def train(
    x: np.ndarray, k: int, seed: int, max_iter: int, tol: float, on_iter: object = None
) -> tuple[np.ndarray, list[dict]]:
    rng = np.random.default_rng(seed)
    cents = x[rng.choice(len(x), k, replace=False)].copy()
    hist: list[dict] = []
    prev, calm = None, 0
    for it in range(1, max_iter + 1):
        t0 = time.time()
        idx, cos = nearest(x, cents)
        obj = float(cos.astype(np.float64).mean())
        counts = np.bincount(idx, minlength=k)
        sums = np.stack([np.bincount(idx, weights=x[:, d], minlength=k) for d in range(DIM)], axis=1)
        empty = np.flatnonzero(counts == 0)
        new = sums / np.maximum(np.linalg.norm(sums, axis=1, keepdims=True), 1e-12)
        if len(empty):  # re-seed with the worst-fitting points
            new[empty] = x[np.argsort(cos)[: len(empty)]]
        cents = new.astype(np.float32)
        rec = {
            "iteration": it,
            "objective": obj,
            "empty_reseeded": len(empty),
            "largest_cluster_share": float(counts.max() / len(x)),
            "seconds": round(time.time() - t0, 2),
        }
        hist.append(rec)
        log("kmeans", **rec)
        if on_iter is not None:
            on_iter(rec)  # type: ignore[operator]
        if prev is not None and abs(obj - prev) / prev < tol:
            calm += 1
            if calm >= 2:
                break
        else:
            calm = 0
        prev = obj
    return cents, hist


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("-k", "--k", type=int, default=4096)  # SageMaker passes a 1-letter hyperparameter as `-k`
    p.add_argument("--sample-size", type=int, default=2_000_000, help="training points drawn from train.npy")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--max-iter", type=int, default=25)
    p.add_argument("--tol", type=float, default=1e-4)
    p.add_argument("--wandb-entity", default="")  # "" = the API key's own org
    p.add_argument("--wandb-project", default="earthgrep-kmeans")
    p.add_argument("--wandb-secret", default="earthgrep/pipeline/WANDB_API_KEY")
    p.add_argument("--data", type=Path, default=Path(os.environ.get("SM_CHANNEL_TRAIN", "/opt/ml/input/data/train")))
    p.add_argument("--model-dir", type=Path, default=Path(os.environ.get("SM_MODEL_DIR", "/opt/ml/model")))
    a = p.parse_args(argv)
    t0 = time.time()
    meta = json.loads((a.data / "meta.json").read_text())
    pool = np.load(a.data / "train.npy", mmap_mode="r")
    rng = np.random.default_rng(a.seed)
    pick = np.sort(rng.choice(len(pool), min(a.sample_size, len(pool)), replace=False))
    x = unit_rows(np.asarray(pool[pick]))
    config = {
        "k": a.k,
        "seed": a.seed,
        "sample_size": len(x),
        "pool_cells": len(pool),
        "year": meta["year"],
        "region": meta["region"],
        "level_m": meta["level_m"],
        "max_iter": a.max_iter,
        "tol": a.tol,
        "git_sha": os.environ.get("EARTHGREP_GIT_SHA", "unknown"),
        "training_job": os.environ.get("TRAINING_JOB_NAME"),
    }
    log("start", **config)
    run = wandb_run(a, config)
    cents, hist = train(x, a.k, a.seed, a.max_iter, a.tol, on_iter=run.log if run else None)  # type: ignore[attr-defined]
    a.model_dir.mkdir(parents=True, exist_ok=True)
    np.save(a.model_dir / "centroids.npy", cents)
    model = {
        **config,
        "objective": hist[-1]["objective"],
        "iterations": len(hist),
        "history": hist,
        "seconds": round(time.time() - t0, 1),
        "format": "centroids.npy: float32 [k, 64], unit rows; cosine = inner product with de-quantised AEF vectors",
        "wandb_url": getattr(run, "url", None),
    }
    write_json(a.model_dir / "model.json", model)
    if run is not None:
        run.summary.update({"final_objective": model["objective"], "iterations": len(hist)})  # type: ignore[attr-defined]
        run.finish()  # type: ignore[attr-defined]
    log("done", objective=model["objective"], iterations=len(hist), seconds=model["seconds"])


if __name__ == "__main__":
    main()
