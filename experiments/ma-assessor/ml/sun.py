"""Where shadows fall in each flight, measured from the photos (no flight metadata exists).

For a sample of views, MassGIS building outlines are moved step by step in every direction; the offset at which the
moved outline (minus the building itself) is darkest is the shadow direction of that flight. The result is one
vector per flight in pixels per metre of height-free offset, written to WORK/sun.json as unit vectors (x right,
y down) plus the typical shadow length in metres.

    python sun.py [n_views]
"""

from __future__ import annotations

import json
import sys

import cv2
import numpy as np

from common import WORK, load_views, outlines, read_pair


def brightness(img: np.ndarray) -> np.ndarray:
    v = img[..., :3].max(-1).astype(np.float32)
    lo, hi = np.percentile(v, [2, 98])
    return (v - lo) / max(hi - lo, 1)


def estimate(n: int = 300) -> dict[str, dict[str, float]]:
    vs = load_views()
    rng = np.random.default_rng(0)
    pick = [vs[i] for i in rng.choice(len(vs), min(n, len(vs)), replace=False)]
    step, rmax = 4, 48  # pixels (15 cm): offsets up to 7.2 m
    offs = [(dx, dy) for dx in range(-rmax, rmax + 1, step) for dy in range(-rmax, rmax + 1, step) if dx or dy]
    acc = {"a": np.zeros(len(offs)), "b": np.zeros(len(offs))}
    cnt = np.zeros(len(offs))
    for v in pick:
        a, b = read_pair(v)
        h, w = a.shape[:2]
        m = np.zeros((h, w), np.uint8)
        for p, _year in outlines(v, (h, w)):
            cv2.fillPoly(m, [np.round(p).astype(np.int32)], 1)
        if m.sum() < 500:
            continue
        md = cv2.dilate(m, np.ones((9, 9), np.uint8))
        da, db = 1 - brightness(a), 1 - brightness(b)
        for i, (dx, dy) in enumerate(offs):
            moved = cv2.warpAffine(m, np.array([[1, 0, dx], [0, 1, dy]], np.float32), (w, h))
            sh = np.minimum(np.asarray(moved, np.uint8), np.asarray(1 - md, np.uint8))
            k = sh.astype(bool)
            if k.sum() < 50:
                continue
            acc["a"][i] += da[k].mean()
            acc["b"][i] += db[k].mean()
            cnt[i] += 1
    out = {}
    for t in ("a", "b"):
        s = acc[t] / np.maximum(cnt, 1)
        # direction: darkness-weighted mean of the offsets in the top 5 %
        top = s >= np.percentile(s, 95)
        o = np.array(offs, float)[top]
        wts = s[top] - s.mean()
        vec = (o * wts[:, None]).sum(0) / wts.sum()
        nrm = float(np.hypot(*vec))
        out[t] = {"ux": float(vec[0] / nrm), "uy": float(vec[1] / nrm), "len_m": round(nrm * 0.15, 2)}
    return out


def load_sun() -> dict[str, dict[str, float]]:
    return json.loads((WORK / "sun.json").read_text())


if __name__ == "__main__":
    r = estimate(int(sys.argv[1]) if len(sys.argv) > 1 else 300)
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "sun.json").write_text(json.dumps(r, indent=1))
    print(r)
