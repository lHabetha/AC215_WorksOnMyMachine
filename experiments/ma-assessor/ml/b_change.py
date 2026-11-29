"""Approach B, step 2: compare the building maps of 2023 and 2025 as objects, with a tolerance for roof lean.

Roofs lean differently in the two flights, so a building moves by up to ~2 m as a whole. Each building object is
therefore matched to the other flight's map after the best local shift (within 2.1 m, chosen by overlap), and only
then compared, with a small 0.3 m tolerance and a lower threshold (0.3) for "was already there". What is left:
- grown part of a building that also stood in 2023 -> `addition`
- a building with no counterpart in 2023 -> `new_building` (no main building on the lot before, or >= 120 m2) or
  `outbuilding`
- a 2023 building with no counterpart in 2025 (or a big part of one) -> `demolition`
Areas are the pixel areas of the changed parts at 0.30 m. The score is hand-set from the probabilities, the
size, and how much of the part lies on a MassGIS outline from a photo up to 2023 (then it is hardly new).

    python b_change.py <out.jsonl>
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from b_seg import PROB, RES
from common import View, cand, load_views, mask_polys, outlines, parcel_mask, write_jsonl

S = 7  # shift search, pixels at 0.30 m (2.1 m)
MIN_M2 = 3.0


def sig(x: float) -> float:
    return float(1 / (1 + np.exp(-x)))


def clean(p: np.ndarray, thr: float = 0.5) -> np.ndarray:
    m = (p > thr).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(m)
    keep = np.zeros(n, bool)
    keep[1:] = st[1:, 4] * RES**2 >= MIN_M2
    return keep[np.asarray(lab, np.int64)]


def best_shift(obj: np.ndarray, other: np.ndarray, box: tuple[int, int, int, int]) -> tuple[int, int, float]:
    """Shift of `other` (within S px) that best covers `obj` inside box: (dx, dy, IoU)."""
    y0, y1, x0, x1 = box
    o = obj[y0:y1, x0:x1]
    best = (0, 0, -1.0)
    H, W = other.shape
    for dy in range(-S, S + 1):
        for dx in range(-S, S + 1):
            ys0, ys1, xs0, xs1 = y0 - dy, y1 - dy, x0 - dx, x1 - dx
            if ys0 < 0 or xs0 < 0 or ys1 > H or xs1 > W:
                continue
            q = other[ys0:ys1, xs0:xs1]
            inter = (o & q).sum()
            iou = inter / max((o | q).sum(), 1)
            if iou > best[2] + 1e-9 or (abs(iou - best[2]) < 1e-9 and abs(dx) + abs(dy) < abs(best[0]) + abs(best[1])):
                best = (dx, dy, float(iou))
    return best


def shifted(m: np.ndarray, dx: int, dy: int) -> np.ndarray:
    return np.roll(np.roll(m, dy, 0), dx, 1)


def compare(p_from: np.ndarray, p_to: np.ndarray, m_from: np.ndarray, m_to: np.ndarray) -> list[dict[str, Any]]:
    """Objects of `to` (and their parts) that `from` lacks after the best local shift."""
    out = []
    n, lab, st, _ = cv2.connectedComponentsWithStats(m_to.astype(np.uint8))
    H, W = m_to.shape
    k3 = np.ones((3, 3), np.uint8)
    for i in range(1, n):
        x, y, w, h, area = st[i]
        obj = lab == i
        pad = S + 4
        box = (max(0, y - pad), min(H, y + h + pad), max(0, x - pad), min(W, x + w + pad))
        dx, dy, iou = best_shift(obj, m_from, box)
        f_sh = shifted(m_from, dx, dy)
        pf_sh = shifted(p_from, dx, dy)
        lost = obj & ~cv2.dilate(f_sh.astype(np.uint8), k3).astype(bool)
        lost = cv2.morphologyEx(lost.astype(np.uint8), cv2.MORPH_OPEN, k3).astype(bool)
        frac = float(lost.sum() / area)
        m2 = float(area * RES**2)
        n2, lab2, st2, _ = cv2.connectedComponentsWithStats(lost.astype(np.uint8))
        for j in range(1, n2):
            if st2[j, 4] * RES**2 < MIN_M2:
                continue
            part = lab2 == j
            out.append(
                {
                    "mask": part,
                    "obj_m2": m2,
                    "obj_frac_new": frac,
                    "iou": iou,
                    "p_to": float(p_to[part].mean()),
                    "p_from": float(pf_sh[part].mean()),
                    "whole": frac > 0.7,
                }
            )
    return out


def detect(
    v: View, probs: tuple[np.ndarray, np.ndarray] | None = None
) -> tuple[list[dict[str, Any]], dict[str, float]]:
    if probs is None:
        d = np.load(PROB / f"{v.key}.npz")
        probs = d["a"].astype(np.float32) / 255, d["b"].astype(np.float32) / 255
    pa, pb = probs
    shape = (int(pa.shape[0]), int(pa.shape[1]))
    old = np.zeros(shape, np.uint8)  # outlines drawn from photos up to 2023: these buildings stood before
    for q, year in outlines(v, shape):
        if year < 2024:
            cv2.fillPoly(old, [np.round(q).astype(np.int32)], 1)
    par = parcel_mask(v, shape)
    ma, mb = clean(pa), clean(pb)
    la, lb = clean(pa, 0.3), clean(pb, 0.3)  # "was it there before?" is asked with a lower threshold
    # a main building on the lot in 2023: a 2023 object >= 60 m2 mostly inside the parcel
    n, lab, st, _ = cv2.connectedComponentsWithStats(ma.astype(np.uint8))
    main_before = any(st[i, 4] * RES**2 >= 60 and par[lab == i].mean() > 0.5 for i in range(1, n))
    out = []
    for c in compare(pa, pb, la, mb):  # in 2025, not in 2023
        m2 = float(c["mask"].sum() * RES**2)
        inside = float(par[c["mask"]].mean())
        if c["whole"]:
            kind = "new_building" if (not main_before and c["obj_m2"] >= 60) or c["obj_m2"] >= 120 else "outbuilding"
        else:
            kind = "addition"
        s = sig(
            1.1 * np.log(m2 / 8)
            + 5 * (c["p_to"] - c["p_from"])
            + 2.0 * (inside - 0.5)
            - 2.2
            + (0.8 if c["whole"] else 0.0)
            - 3.0 * float(old[c["mask"]].mean())
        )
        out.append((kind, s, c, inside))
    for c in compare(pb, pa, lb, ma):  # in 2023, not in 2025
        m2 = float(c["mask"].sum() * RES**2)
        inside = float(par[c["mask"]].mean())
        s = sig(
            1.1 * np.log(m2 / 10)
            + 5 * (c["p_to"] - c["p_from"])
            + 2.0 * (inside - 0.5)
            - 2.6
            + (1.0 if c["whole"] else 0.0)
            + 1.0 * (float(old[c["mask"]].mean()) - 0.5)
        )
        out.append(("demolition", s, c, inside))
    cands = []
    for kind, s, c, inside in out:
        m = c["mask"]
        ps = mask_polys(m, eps_px=1.0)
        if ps:
            more = {"old": round(float(old[m].mean()), 2), "p_to": round(c["p_to"], 2), "p_from": round(c["p_from"], 2)}
            cands.append(cand(kind, s, ps[0], shape, RES, area_px=float(m.sum()), inside=round(inside, 2), **more))
    bld_b = float((mb & par).sum() * RES**2)
    bld_a = float((ma & par).sum() * RES**2)
    return cands, {"bld_m2_2023": round(bld_a, 1), "bld_m2_2025": round(bld_b, 1)}


def main(out: str) -> None:
    rows, times = [], []
    for v in load_views():
        if not (PROB / f"{v.key}.npz").exists():
            continue
        t = time.perf_counter()
        cs, info = detect(v)
        times.append(time.perf_counter() - t)
        rows.append({"parcel_id": v.parcel_id, "view": v.view, "candidates": cs, **info})
    write_jsonl(Path(out), rows)
    print(f"{len(rows)} views, comparison {np.mean(times):.3f} CPU s per view")


if __name__ == "__main__":
    main(sys.argv[1])
