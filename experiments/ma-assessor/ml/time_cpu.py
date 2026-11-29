"""CPU seconds per view of every step, on one thread of this Mac, and the estimate for a 64-vCPU server.

    python time_cpu.py [n_views] > results/timing.json

The estimate is: views per parcel (4,058 / 4,000) x parcels x seconds x SLOW / 64. SLOW = 2 because a vCPU of a
server (half a core, lower clock) does roughly half the work of one performance core of an M5 Pro. SLOW is an
assumption, not a measurement. Reading the source photos from storage is not included.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Callable
from typing import Any

os.environ["OMP_NUM_THREADS"] = "1"
os.environ["MA_DEVICE"] = "cpu"

import cv2
import numpy as np
import torch

import a_classic
import b_change
import d_pool
import e_pair
import m_record
from b_seg import CACHE, MEAN, STD, build_model, predict_img
from common import load_views, read_pair
from sun import load_sun

SLOW = 2.0
VIEWS_PER_PARCEL = 4058 / 4000


def timed(fn: Callable[[Any], Any], views: list[Any]) -> float:
    fn(views[0])  # warm up
    t = time.perf_counter()
    for v in views:
        fn(v)
    return (time.perf_counter() - t) / len(views)


def main(n: int) -> None:
    torch.set_num_threads(1)
    cv2.setNumThreads(1)
    cpu = torch.device("cpu")
    vs = load_views()
    vs = [vs[i] for i in np.random.default_rng(5).choice(len(vs), n, replace=False)]
    sun = load_sun()
    pairs = {v.key: read_pair(v) for v in vs}
    unet, pool = build_model(quiet=True).eval(), d_pool.pool_model(None).eval()
    pair = e_pair.pair_model(None).eval()

    def both(model: Any, v: Any, four: bool) -> None:
        d = np.load(CACHE / f"{v.key}.npz")
        for k in ("a", "b"):
            if four:
                predict_img(model, d[k], cpu, d_pool.M4, d_pool.S4)
            else:
                predict_img(model, d[k][..., :3], cpu, MEAN, STD)

    def network(v: Any) -> None:
        d = np.load(CACHE / f"{v.key}.npz")
        e_pair.predict_pair(pair, d["a"], d["b"], cpu)

    s = {
        "read photos": timed(read_pair, vs),
        "M": timed(m_record.detect, vs),
        "A": timed(lambda v: a_classic.detect(v, sun, pairs[v.key]), vs),
        "B": timed(lambda v: both(unet, v, False), vs) + timed(b_change.detect, vs),
        "D": timed(lambda v: both(pool, v, True), vs) + timed(d_pool.detect, vs),
        "E": timed(network, vs) + timed(e_pair.detect, vs),
    }
    s["fused (M, A, B, E and reading)"] = sum(s[k] for k in ("read photos", "M", "A", "B", "E"))
    out = {}
    for k, sec in s.items():
        hours = {f"hours_{p}": round(p * VIEWS_PER_PARCEL * sec * SLOW / 64 / 3600, 2) for p in (27000, 161000)}
        out[k] = {"cpu_s_per_view_1_thread": round(sec, 3), **hours}
    print(json.dumps({"views": n, "slow_factor_assumed": SLOW, "methods": out}, indent=1))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 20)
