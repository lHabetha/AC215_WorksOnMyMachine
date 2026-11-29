"""Approach A: classic change detection, no learning (improves `../classical.py`). Per view:

1. Match the flights: 2025 is sharper, so it is blurred to 2023's softness; brightness is percentile-matched per view.
2. Shadow masks per flight (dark in RGB AND near infrared). The sun stood on opposite sides, so a pixel that is in
   shadow in EITHER flight cannot be compared by brightness or colour. There only NDVI (largely shadow-robust) counts,
   with a stricter threshold.
3. A pixel changed when chromaticity, NDVI or brightness moved, and the best match within 1.2 m (roof lean, residual
   offset) in BOTH directions still differs.
4. Blobs (>= 2 m2) become objects. Each object is described by: NDVI before/after, colour, water colour, rectangularity,
   overlap with MassGIS outlines (as drawn, dilated 1.5 m for lean), and whether a NEW shadow appears beside it on the
   2025 sun side (= it stands up: building) or an OLD shadow vanished on the 2023 sun side (= something tall is gone).
5. Hand-set rules give the kind; a hand-set score combines contrast, size, shape, shadow-free share and how much of it
   lies inside the parcel. Nothing is fitted to evaluation labels. Every object stays in the list, ranked.

    python a_classic.py <out.jsonl> [--ids ids.txt] [--limit N] [--workers 10]
"""

from __future__ import annotations

import argparse
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from common import View, box_poly, cand, load_views, mask_polys, outlines, parcel_mask, read_pair, write_jsonl
from sun import load_sun

TOL_PX = 8  # 1.2 m at 15 cm: roof lean and residual offset


def feats(img: np.ndarray, blur: float) -> dict[str, np.ndarray]:
    a = cv2.GaussianBlur(img, (0, 0), blur).astype(np.float32) + 1
    s = a[..., :3].sum(-1)
    v = a[..., :3].max(-1)
    mn = a[..., :3].min(-1)
    lo, hi = np.percentile(v, [2, 98])
    nlo, nhi = np.percentile(a[..., 3], [2, 98])
    return {
        "r": a[..., 0] / s,
        "g": a[..., 1] / s,
        "b": a[..., 2] / s,
        "v": v,
        "sat": (v - mn) / v,
        "n": (v - lo) / max(hi - lo, 1),
        "nirn": (a[..., 3] - nlo) / max(nhi - nlo, 1),
        "ndvi": (a[..., 3] - a[..., 0]) / (a[..., 3] + a[..., 0]),
    }


def shadow(f: dict[str, np.ndarray]) -> np.ndarray:
    d = (f["n"] < 0.27) & (f["nirn"] < 0.35)
    return cv2.dilate(d.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)


def water(f: dict[str, np.ndarray]) -> np.ndarray:
    """Open pool water: blue/turquoise, near infrared very low, not black."""
    return (f["b"] > 0.36) & (f["r"] < 0.29) & (f["ndvi"] < -0.1) & (f["n"] > 0.25)


def best_match(x: np.ndarray, y: np.ndarray, rad: int) -> np.ndarray:
    """How far x lies outside y's local range within rad pixels (0 when some nearby y matches)."""
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * rad + 1, 2 * rad + 1))
    return np.maximum(0, np.maximum(cv2.erode(y, k) - x, x - cv2.dilate(y, k)))


def sym(a: np.ndarray, b: np.ndarray, rad: int) -> np.ndarray:
    return np.minimum(best_match(b, a, rad), best_match(a, b, rad))


def shift(m: np.ndarray, dx: float, dy: float) -> np.ndarray:
    h, w = m.shape
    return cv2.warpAffine(m.astype(np.uint8), np.array([[1, 0, dx], [0, 1, dy]], np.float32), (w, h)).astype(bool)


def ring_side(m: np.ndarray, ux: float, uy: float, px: float) -> np.ndarray:
    """The band beside a mask on the side (ux, uy), px pixels deep."""
    out = np.zeros_like(m)
    for k in (0.35, 0.7, 1.0):
        out |= shift(m, ux * px * k, uy * px * k)
    return out & ~cv2.dilate(m.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)


def sig(x: float) -> float:
    return float(1 / (1 + np.exp(-x)))


def detect(
    v: View, sun: dict[str, dict[str, float]], pair: tuple[np.ndarray, np.ndarray] | None = None
) -> list[dict[str, Any]]:
    o, n = pair or read_pair(v)
    if not o[..., :3].any() or not n[..., :3].any():
        return []
    shape = o.shape[:2]
    mpp = v.m_per_px
    apx = mpp**2
    par = parcel_mask(v, shape)
    near = cv2.dilate(par.astype(np.uint8), np.ones((15, 15), np.uint8)).astype(bool)
    a, b = feats(o, 1.4), feats(n, 2.0)  # 2025 is sharper: blur it more
    sa, sb = shadow(a), shadow(b)
    lit = ~(sa | sb)
    for k in ("r", "b", "ndvi"):  # overall colour balance between flights, on lit ground
        if lit.any():
            b[k] = b[k] - np.median(b[k][lit] - a[k][lit])
    d = {k: sym(a[k], b[k], TOL_PX) for k in ("r", "b", "ndvi", "n", "sat")}
    strong_lit = (d["ndvi"] > 0.10) | (d["r"] > 0.025) | (d["b"] > 0.03) | (d["n"] > 0.28) | (d["sat"] > 0.12)
    strong_dark = d["ndvi"] > 0.18
    ch = ((strong_lit & lit) | (strong_dark & ~lit)) & near
    ch = cv2.morphologyEx(ch.astype(np.uint8), cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    ch = cv2.morphologyEx(ch, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))

    # MassGIS outlines (mostly 2011/12): what stood before. Dilated 1.5 m for lean and offset.
    bld = np.zeros(shape, np.uint8)
    for p, _year in outlines(v, shape):
        cv2.fillPoly(bld, [np.round(p).astype(np.int32)], 1)
    bld_d = cv2.dilate(bld, np.ones((21, 21), np.uint8)).astype(bool)
    main_before = (bld.astype(bool) & par).sum() * apx >= 50 or ((a["ndvi"] < 0.05) & par & lit).sum() * apx > 400
    wa, wb = water(a), water(b)
    wa_d = cv2.dilate(wa.astype(np.uint8), np.ones((15, 15), np.uint8)).astype(bool)
    veg_a, veg_b = a["ndvi"] > 0.12, b["ndvi"] > 0.12

    out: list[dict[str, Any]] = []
    nlab, lab, st, _ = cv2.connectedComponentsWithStats(ch)
    for i in range(1, nlab):
        area_px = st[i, 4]
        if area_px * apx < 2.0:
            continue
        m = lab == i
        area = area_px * apx
        inside = float((m & par).sum() / area_px)
        x, y, w_, h_ = st[i, :4]
        polys = mask_polys(m)
        if not polys:
            continue
        rect = cv2.minAreaRect(polys[0].astype(np.float32))
        rectness = float(area_px / max(rect[1][0] * rect[1][1], 1))
        nd_a, nd_b = float(a["ndvi"][m].mean()), float(b["ndvi"][m].mean())
        dn = float(b["n"][m].mean() - a["n"][m].mean())
        lit_share = float(lit[m].mean())
        on_bld = float(bld_d[m].mean())
        # Does it stand up? New shadow beside it on the 2025 sun side, absent in 2023 on that side.
        side_b = ring_side(m, sun["b"]["ux"], sun["b"]["uy"], 2.5 / mpp)
        side_a = ring_side(m, sun["a"]["ux"], sun["a"]["uy"], 2.5 / mpp)
        new_shadow = float((sb[side_b] & ~sa[side_b]).mean()) if side_b.any() else 0.0
        gone_shadow = float((sa[side_a] & ~sb[side_a]).mean()) if side_a.any() else 0.0
        contrast = float(np.mean([d["ndvi"][m].mean() / 0.10, d["n"][m].mean() / 0.28, d["r"][m].mean() / 0.025]))
        built_b = nd_b < 0.08 and float(veg_a[m].mean()) > 0.4  # vegetation -> built/bare
        built_a = nd_a < 0.08 and float(veg_b[m].mean()) > 0.4  # built/bare -> vegetation
        new_water = float((wb & ~wa_d)[m].mean())
        grey = float(b["sat"][m].mean()) < 0.18
        brown = float(b["r"][m].mean()) > 0.37 and float(b["sat"][m].mean()) > 0.2
        dark_blue = float(b["n"][m].mean()) < 0.35 and float(b["b"][m].mean()) > 0.34 and dn < -0.15

        base = 0.9 * np.log1p(area / 6) + 0.5 * min(contrast, 3) + 1.2 * lit_share + 1.5 * (inside - 0.5) - 3.2
        kind, extra = "other", 0.0
        if new_water > 0.35 and 6 <= area <= 200:
            kind, extra = "pool", 1.5 + 2 * new_water
        elif built_a and on_bld > 0.5 and area >= 15:
            kind, extra = "demolition", 0.6 + 2 * gone_shadow
        elif dark_blue and on_bld > 0.6 and rectness > 0.7 and area >= 6:
            kind, extra = "solar", 0.8
        elif built_b and new_shadow > 0.25:
            if on_bld > 0.5:
                kind = "addition" if area >= 4 else "other"
            elif not main_before and area >= 50:
                kind = "new_building"
            else:
                kind = "outbuilding" if area < 150 else "new_building"
            extra = 0.5 + 2.5 * new_shadow + 0.6 * (rectness > 0.75)
        elif built_b and rectness > 0.6 and 15 <= area <= 90 and not grey and nd_b < 0:
            kind, extra = "pool", 0.3  # covered pool: a uniform rectangle (weak rule)
        elif built_b and brown and on_bld < 0.5 and area >= 7:
            kind, extra = "deck", 0.3
        elif built_b and float(b["n"][m].mean()) > 0.55 and not grey and area >= 80:
            kind, extra = "site_work", 0.4  # bright bare ground
        elif built_b and area >= 25:
            kind, extra = "paving", 0.2 + 0.3 * grey
        elif built_a and area >= 6:
            kind, extra = "other", 0.0  # built -> green (lawn on a former drive): rarely matters
        else:
            extra = -0.6
        score = sig(base + extra)
        if kind in ("addition", "outbuilding", "new_building", "demolition", "deck", "paving", "pool"):
            poly = polys[0]
        else:
            poly = box_poly(x, y, x + w_, y + h_)
        out.append(
            cand(
                kind,
                score,
                poly,
                shape,
                mpp,
                area_px=area_px,
                inside=round(inside, 2),
                lit=round(lit_share, 2),
                new_shadow=round(new_shadow, 2),
            )
        )
    out.sort(key=lambda c: -c["score"])
    return out[:20]


def run(v: View) -> tuple[dict[str, Any], float]:
    cv2.setNumThreads(1)
    t = time.perf_counter()
    cs = detect(v, load_sun())
    return {"parcel_id": v.parcel_id, "view": v.view, "candidates": cs}, time.perf_counter() - t


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--ids")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=10)
    a = ap.parse_args()
    vs = load_views(ids=Path(a.ids).read_text().split() if a.ids else None)
    vs = vs[: a.limit] if a.limit else vs
    t0 = time.perf_counter()
    with ProcessPoolExecutor(a.workers) as ex:
        res = list(ex.map(run, vs, chunksize=4))
    wall = time.perf_counter() - t0
    write_jsonl(Path(a.out), [r for r, _ in res])
    cpu = float(np.mean([s for _, s in res]))
    print(f"{len(vs)} views, wall {wall:.1f} s ({a.workers} workers), {cpu:.3f} CPU s per view (one core)")


if __name__ == "__main__":
    main()
