"""Contact sheets of one method's results, to look at them: 2023 left, 2025 right, the candidate outlined in red.

    python look.py <out.jsonl> <sheet.jpg> [--kind pool] [--mode top|random|mid] [--n 24] [--seed 0]
    python look.py synth <out dir>               # synthetic pairs: 2023, 2025, class map

`top` = the best candidates, `random` = any candidate, `mid` = random among the best 10 % (but not the first 24).
Each tile is a 36 m window (or larger for a large candidate). Sheets stay outside git.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from common import View, load_views, read_jsonl, read_pair

T = 230


def tile(v: View, c: dict[str, Any]) -> np.ndarray:
    a, b = read_pair(v)
    h, w = a.shape[:2]
    p = np.array(c["poly"], float) / 1000 * [w, h]
    cx, cy = (p.min(0) + p.max(0)) / 2
    half = max(18 / v.m_per_px, np.ptp(p, axis=0).max() * 0.75)
    x0, y0 = round(cx - half), round(cy - half)
    side = round(2 * half)
    k = T / side
    out = []
    for img in (a, b):
        m = np.array([[k, 0, -x0 * k], [0, k, -y0 * k]], np.float32)
        t = np.ascontiguousarray(cv2.warpAffine(img[..., :3], m, (T, T), flags=cv2.INTER_AREA))
        cv2.polylines(t, [np.round((p - [x0, y0]) * k).astype(np.int32)], True, (255, 0, 0), 1, cv2.LINE_AA)
        out.append(t)
    r = np.hstack(out)
    cv2.putText(r, f"{c['kind'][:9]} {c['score']:.2f} {c['area_m2']:.0f}m2", (4, 14), 0, 0.42, (255, 255, 0), 1)
    return np.pad(r, ((0, 4), (0, 4), (0, 0)))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--kind")
    ap.add_argument("--mode", default="top")
    ap.add_argument("--n", type=int, default=24)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    if a.src == "synth":
        from synth import demo

        return demo(load_views(), a.out)
    vs = {v.key: v for v in load_views()}
    cs = [(c["score"], f"{r['parcel_id']}_{r['view']}", c) for r in read_jsonl(Path(a.src)) for c in r["candidates"]
          if not a.kind or c["kind"] == a.kind]  # fmt: skip
    cs.sort(key=lambda x: -x[0])
    rng = np.random.default_rng(a.seed)
    if a.mode != "top":
        pool = cs[a.n : max(a.n * 2, len(cs) // 10)] if a.mode == "mid" else cs
        cs = [pool[i] for i in rng.choice(len(pool), min(a.n, len(pool)), replace=False)]
    tiles = [tile(vs[k], c) for _, k, c in cs[: a.n]]
    tiles += [np.zeros_like(tiles[0])] * (-len(tiles) % 4)
    sheet = np.vstack([np.hstack(tiles[i : i + 4]) for i in range(0, len(tiles), 4)])
    cv2.imwrite(a.out, cv2.cvtColor(sheet, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 85])
    print(a.out, len(cs))


if __name__ == "__main__":
    main()
