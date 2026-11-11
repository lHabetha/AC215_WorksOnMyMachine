"""Helpers shared by the pipeline steps. They run inside AWS's scikit-learn container (Python 3.9+, numpy), not in
the src/ workspace (Python 3.14), so they cannot import `earthgrep`; the few lines they need are repeated here and
follow `earthgrep.aef` (src/common/earthgrep/aef.py) exactly.

Data specs from the AlphaEarth dataset README
(https://developers.google.com/earth-engine/guides/aef_on_gcs_readme): 64 int8 channels, -128 = masked (all
channels), de-quantise with ((v / 127.5) ** 2) * sign(v); de-quantised vectors have unit length.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

DIM = 64
MASKED = -128
CHUNK = 16_384  # rows per matrix product: 16,384 x 4,096 float32 scores = 268 MB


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
    for s in range(0, len(x), CHUNK):
        scores = x[s : s + CHUNK] @ ct
        i = scores.argmax(1)
        idx[s : s + CHUNK] = i
        cos[s : s + CHUNK] = scores[np.arange(len(i)), i]
    return idx, cos


def write_json(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n")


def log(msg: str, **kv: object) -> None:
    """One JSON line per event: SageMaker sends stdout to CloudWatch Logs (/aws/sagemaker/*Jobs)."""
    print(json.dumps({"t": round(time.time(), 1), "msg": msg, **kv}, default=str), flush=True)
