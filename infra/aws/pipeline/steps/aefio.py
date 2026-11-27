"""Helpers shared by the pipeline steps. They run inside AWS's scikit-learn container (Python 3.9+, numpy), not in
the src/ workspace (Python 3.14), so they cannot import `earthgrep`; the few lines they need are repeated here and
follow `earthgrep.aef` (src/common/earthgrep/aef.py) exactly.

Data specs from the AlphaEarth dataset README
(https://developers.google.com/earth-engine/guides/aef_on_gcs_readme): 64 int8 channels, -128 = masked (all
channels), de-quantise with ((v / 127.5) ** 2) * sign(v); de-quantised vectors have unit length.
"""

from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

DIM = 64
MASKED = -128
CHUNK = 16_384  # rows per matrix product at k = 4,096: 16,384 x 4,096 float32 scores = 268 MB
SCORES = 2**28  # floats per chunk of scores (1 GB); at k = 65,536 a chunk is 4,096 rows


def dequantise(v: np.ndarray) -> np.ndarray:
    """int8 -> float32 per the dataset README (masked rows must be dropped before)."""
    a = v.astype(np.float32)
    return (a / 127.5) ** 2 * np.sign(a)


def unit_rows(v: np.ndarray) -> np.ndarray:
    """int8 [n, 64] -> float32 unit rows (the README's vectors are unit length up to quantisation)."""
    f = dequantise(v)
    f /= np.maximum(np.linalg.norm(f, axis=1, keepdims=True), 1e-12)
    return f


def nearest(x: np.ndarray, cents: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Index and cosine of the nearest centroid of every row (unit rows, so inner product = cosine)."""
    idx = np.empty(len(x), np.int64)
    cos = np.empty(len(x), np.float32)
    ct = np.ascontiguousarray(cents.T, np.float32)
    rows = max(256, min(CHUNK, SCORES // len(cents)))

    def part(s: int) -> None:
        scores = x[s : s + rows] @ ct
        i = scores.argmax(1)
        idx[s : s + rows] = i
        cos[s : s + rows] = scores[np.arange(len(i)), i]

    # argmax is single-threaded in numpy, so chunks run in parallel (matmul and argmax release the GIL). On 96 vCPUs
    # at k = 65,536 this is what keeps one k-means iteration under a minute.
    workers = min(os.cpu_count() or 1, 64, max(1, len(x) // rows))
    if workers == 1:
        for s in range(0, len(x), rows):
            part(s)
    else:
        with ThreadPoolExecutor(workers) as pool:
            list(pool.map(part, range(0, len(x), rows)))
    return idx, cos


def write_json(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n")


def log(msg: str, **kv: object) -> None:
    """One JSON line per event: SageMaker sends stdout to CloudWatch Logs (/aws/sagemaker/*Jobs)."""
    print(json.dumps({"t": round(time.time(), 1), "msg": msg, **kv}, default=str), flush=True)
