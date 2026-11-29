"""Approach A: classic change detection, no learned model. Per view, inside the parcel:

1. Shadow-robust features at 15 cm, smoothed to 30 cm: NDVI, chromaticity (r, g share of RGB), and log brightness after
   matching the two flights' percentiles on the view.
2. A pixel changed when the chromaticity or NDVI moved a lot AND neither photo is in shadow there (the sun stood on
   opposite sides, so shadow pixels of EITHER flight say nothing), and the best match within 1.2 m (lean, rest offset)
   still differs.
3. Blobs of at least 4 m2 after opening. Features per view: areas of vegetation -> built, built -> vegetation, other
   strong change, new pool-coloured water, largest blob and its shape.

    python classical.py <ids.txt> <out.jsonl>
"""

import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np

import photos
from export_views import views
from sheets import parcels

A_PX = photos.RES**2


def mask(geom, w, shape) -> np.ndarray:
    m = np.zeros(shape, np.uint8)
    l, _, _, t = w
    for poly in getattr(geom, "geoms", [geom]):
        if poly.geom_type == "Polygon":
            xy = np.array(poly.exterior.coords)[:, :2]
            cv2.fillPoly(m, [np.round(np.stack([(xy[:, 0] - l), (t - xy[:, 1])], 1) / photos.RES).astype(np.int32)], 1)
    return m.astype(bool)


def feats(img: np.ndarray) -> dict[str, np.ndarray]:
    a = cv2.GaussianBlur(img, (0, 0), 1.6).astype(np.float32) + 1
    s = a[..., :3].sum(-1)
    v = a[..., :3].max(-1)
    sat = (v - a[..., :3].min(-1)) / v
    return {"r": a[..., 0] / s, "g": a[..., 1] / s, "b": a[..., 2] / s, "v": v, "sat": sat,
            "ndvi": (a[..., 3] - a[..., 0]) / (a[..., 3] + a[..., 0]), "nir": a[..., 3]}  # fmt: skip


def water(f: dict[str, np.ndarray]) -> np.ndarray:
    """Pool water: blue or turquoise (blue and green over red), near infrared very low, not black."""
    return (f["b"] > 0.36) & (f["r"] < 0.29) & (f["ndvi"] < -0.12) & (f["v"] > 70)


def best_match(x: np.ndarray, y: np.ndarray, rad: int) -> np.ndarray:
    """|x - y| where y may be anything between its local minimum and maximum within rad pixels."""
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * rad + 1, 2 * rad + 1))
    lo, hi = cv2.erode(y, k), cv2.dilate(y, k)
    return np.maximum(0, np.maximum(lo - x, x - hi))


def blobs(m: np.ndarray, min_m2: float = 4.0):
    m = cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
    n, _, st, c = cv2.connectedComponentsWithStats(m)
    return [(st[i, 4] * A_PX, st[i, :4].tolist(), c[i].tolist()) for i in range(1, n) if st[i, 4] * A_PX >= min_m2]


def one(loc: str) -> list[dict]:
    out = []
    for v, w in enumerate(views(loc)):
        w = photos.snap(w)
        o, n, _ = photos.pair(w)
        if not o[..., :3].any() or not n[..., :3].any():
            continue
        m = mask(parcels().geometry.loc[loc], w, o.shape[:2])
        a, b = feats(o), feats(n)
        for f in (a, b):
            lo, hi = np.percentile(f["v"], [2, 98])
            f["n"] = (f["v"] - lo) / max(hi - lo, 1)
        dark = (a["n"] < 0.28) | (b["n"] < 0.28)
        dark = cv2.dilate(dark.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
        for k in ("r", "b", "ndvi"):  # the flights' overall colour balance
            b[k] = b[k] - np.median(b[k][~dark] - a[k][~dark]) if (~dark).any() else b[k]
        d = {k: best_match(b[k], a[k], 8) for k in ("r", "b", "ndvi", "n")}
        strong = (d["ndvi"] > 0.10) | (d["r"] > 0.025) | (d["b"] > 0.03) | (d["n"] > 0.30)
        ch = strong & ~dark & m
        veg_a, veg_b = a["ndvi"] > 0.12, b["ndvi"] > 0.12
        wa, wb = water(feats(o)), water(feats(n))
        wa = cv2.dilate(wa.astype(np.uint8), np.ones((15, 15), np.uint8)).astype(bool)
        r = {"parcel_id": loc, "view": v, "m2": float(m.sum() * A_PX), "dark": float(dark[m].mean()) if m.any() else 0}
        for name, mm in (("all", ch), ("built", ch & veg_a & ~veg_b), ("green", ch & ~veg_a & veg_b),
                         ("bright", ch & (b["n"] - a["n"] > 0.3)), ("pool", wb & ~wa & m)):  # fmt: skip
            bl = sorted(blobs(mm, 6.0 if name == "pool" else 4.0), reverse=True)
            r[f"{name}_m2"] = round(sum(x[0] for x in bl), 1)
            r[f"{name}_max"] = round(bl[0][0], 1) if bl else 0.0
            r[f"{name}_n"] = len(bl)
            if bl:
                r[f"{name}_box"] = [round(x / o.shape[1], 4) for x in bl[0][1]]
        out.append(r)
    return out


def main(ids: str, out: str) -> None:
    locs = Path(ids).read_text().split()
    parcels()
    with ProcessPoolExecutor(60) as ex, open(out, "w") as f:
        for rows in ex.map(one, locs, chunksize=8):
            for r in rows:
                f.write(json.dumps(r) + "\n")
    print(len(locs), "parcels")


if __name__ == "__main__":
    main(*sys.argv[1:3])
