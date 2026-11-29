"""Synthetic changes for training small heads (C, D) without any evaluation label.

A real before/after pair (most views have no change) gets one or more pasted objects in ONE flight:
- `building` (class 1): a real roof cut from another view along its MassGIS outline (2025 pictures for pastes into
  2025, 2023 for 2023), turned by a multiple of 90 degrees, with a cast shadow in the target flight's sun direction
  (length from the object size), feathered edges. Placed on open ground, or touching an existing building (addition).
- `pool` (class 2): drawn: rectangle, rounded or kidney shape; open water (turquoise gradient, near infrared very
  low) or a cover (dark green, navy, black, tan, grey-blue); a light coping ring and often a paved surround.
- `flat` (class 3): deck (wood planks), patio (pavers), driveway (asphalt or gravel); decks touch a building.
- `gone` (class 4): a building pasted into 2023 only (= demolished by 2025).
- `site` (class 5): a large patch of bare sand or soil.
Pastes into 2023 are blurred to 2023's softness. Returns the edited RGBN pictures and a per-pixel class map
(255 = ignore: the pasted shadows and a thin rim).
"""

from __future__ import annotations

from typing import Any, Protocol

import cv2
import numpy as np

from common import View, outlines, parcel_mask, read_pair

CLASSES = ("none", "building", "pool", "flat", "gone", "site")
IGNORE = 255


def _feather(m: np.ndarray, px: float) -> np.ndarray:
    return np.clip(cv2.GaussianBlur(m.astype(np.float32), (0, 0), max(px, 0.5)), 0, 1)


def _blend(dst: np.ndarray, src: np.ndarray, alpha: np.ndarray) -> None:
    dst[:] = np.clip(dst * (1 - alpha[..., None]) + src * alpha[..., None], 0, 255)


def _shadow(
    img: np.ndarray, m: np.ndarray, sun: dict[str, float], length_px: float, rng: np.random.Generator
) -> np.ndarray:
    """Darken the ground the object's shadow falls on. Returns the shadow mask."""
    h, w = m.shape
    sh = np.zeros_like(m, np.uint8)
    for k in np.linspace(0.2, 1.0, 6):
        M = np.array([[1, 0, sun["ux"] * length_px * k], [0, 1, sun["uy"] * length_px * k]], np.float32)
        sh |= np.asarray(cv2.warpAffine(m.astype(np.uint8), M, (w, h)), np.uint8)
    sh = sh.astype(bool) & ~m.astype(bool)
    f = rng.uniform(0.35, 0.6)
    a = _feather(sh, 1.2) * (1 - f)
    img[:] = np.clip(img * (1 - a[..., None]), 0, 255)
    return sh


def _texture(kind: str, shape: tuple[int, int], rng: np.random.Generator, mpp: float) -> np.ndarray:
    h, w = shape
    noise = rng.normal(0, 1, (h, w)).astype(np.float32)
    if kind == "wood":
        base = np.array([rng.uniform(120, 170), rng.uniform(90, 125), rng.uniform(60, 90), rng.uniform(110, 150)])
        period = max(2, round(0.14 / mpp))
        axis = np.arange(w if rng.random() < 0.5 else h)
        stripes = (axis % period == 0).astype(np.float32) * -25
        st = np.tile(stripes, (h, 1)) if len(axis) == w else np.tile(stripes[:, None], (1, w))
        t = base[None, None, :] + (st + 6 * noise)[..., None]
    elif kind == "pavers":
        base = np.array([rng.uniform(150, 200)] * 3) * [1, rng.uniform(0.93, 1.0), rng.uniform(0.8, 0.95)]
        base = np.append(base, base[0] * 0.8)
        g = max(2, round(0.45 / mpp))
        yy, xx = np.mgrid[0:h, 0:w]
        grid = ((yy % g == 0) | (xx % g == 0)).astype(np.float32) * -30
        t = base[None, None, :] + (grid + 8 * noise)[..., None]
    elif kind == "asphalt":
        v = rng.uniform(55, 110)
        t = np.array([v, v, v * 1.03, v * 0.9])[None, None, :] + (7 * noise)[..., None]
    elif kind == "gravel":
        v = rng.uniform(150, 200)
        t = np.array([v, v * 0.96, v * 0.88, v * 0.85])[None, None, :] + (14 * noise)[..., None]
    else:  # sand / soil
        v = rng.uniform(140, 210)
        t = (
            np.array([v, v * 0.88, v * 0.7, v * 0.85])[None, None, :]
            + (10 * cv2.GaussianBlur(noise, (0, 0), 3))[..., None]
        )
    return np.clip(t, 0, 255).astype(np.float32)


def _shape_mask(
    shape: tuple[int, int], cx: float, cy: float, w_px: float, h_px: float, ang: float, kind: str
) -> np.ndarray:
    m = np.zeros(shape, np.uint8)
    if kind == "kidney":
        for dx, s in ((-0.25, 0.55), (0.25, 0.45)):
            c = (round(cx + dx * w_px * np.cos(ang)), round(cy + dx * w_px * np.sin(ang)))
            cv2.ellipse(m, c, (max(1, round(w_px * s / 1.6)), max(1, round(h_px / 2))), np.degrees(ang), 0, 360, 1, -1)
    else:
        box = cv2.boxPoints(((cx, cy), (w_px, h_px), np.degrees(ang)))
        cv2.fillPoly(m, [np.round(box).astype(np.int32)], 1)
        if kind == "rounded":
            m = cv2.morphologyEx(
                m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (int(h_px / 3) | 1,) * 2)
            )
    return m.astype(bool)


def _free_spot(
    free: np.ndarray, size: int, rng: np.random.Generator, near: np.ndarray | None = None
) -> tuple[int, int] | None:
    """A centre where a size x size square lies in free ground (and touches `near` when given)."""
    k = np.ones((size | 1, size | 1), np.uint8)
    ok = cv2.erode(free.astype(np.uint8), k).astype(bool)
    if near is not None:
        ring = cv2.dilate(near.astype(np.uint8), np.ones((size // 2 * 2 + 3,) * 2, np.uint8)).astype(bool)
        ok &= ring
    ys, xs = np.nonzero(ok)
    if not len(ys):
        return None
    i = int(rng.integers(len(ys)))
    return int(xs[i]), int(ys[i])


class Cutter(Protocol):
    """Anything that gives roofs to paste."""

    items: dict[str, list[tuple[np.ndarray, np.ndarray]]]

    def pick(self, t: str, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]: ...


class Donors:
    """Roofs to paste: (RGBN cut-out, mask, year tag) taken from other views along MassGIS outlines."""

    def __init__(self, views: list[View], n: int, rng: np.random.Generator) -> None:
        self.items: dict[str, list[tuple[np.ndarray, np.ndarray]]] = {"a": [], "b": []}
        for v in [views[i] for i in rng.choice(len(views), min(n, len(views)), replace=False)]:
            a, b = read_pair(v)
            shape = a.shape[:2]
            for p, year in outlines(v, shape):
                area = cv2.contourArea(p.astype(np.float32)) * v.m_per_px**2
                if not 6 <= area <= 260:
                    continue
                x0, y0 = np.floor(p.min(0)).astype(int) - 3
                x1, y1 = np.ceil(p.max(0)).astype(int) + 3
                if x0 < 0 or y0 < 0 or x1 > shape[1] or y1 > shape[0]:
                    continue
                m = np.zeros((y1 - y0, x1 - x0), np.uint8)
                cv2.fillPoly(m, [np.round(p - [x0, y0]).astype(np.int32)], 1)
                m = cv2.erode(m, np.ones((3, 3), np.uint8))  # outlines lean: keep the sure part
                for t, img in (("a", a), ("b", b)):
                    if t == "a" and year >= 2024:
                        continue
                    crop = img[y0:y1, x0:x1].astype(np.float32)
                    if crop[..., :3][m.astype(bool)].mean() < 40:  # a black roof cut-out is mostly shadow: skip
                        continue
                    self.items[t].append((crop, m.astype(bool)))

    def pick(self, t: str, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
        crop, m = self.items[t][int(rng.integers(len(self.items[t])))]
        k = int(rng.integers(4))
        return np.rot90(crop, k).copy(), np.rot90(m, k).copy()


def make(
    v: View, donors: Cutter | None, sun: dict[str, dict[str, float]], rng: np.random.Generator, p_clean: float = 0.3
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(2023 RGBN float, 2025 RGBN float, class map for 'new in 2025' semantics, parcel mask)."""
    a, b = (x.astype(np.float32) for x in read_pair(v))
    shape = a.shape[:2]
    mpp = v.m_per_px
    lab = np.zeros(shape, np.uint8)
    par = parcel_mask(v, shape)
    bld = np.zeros(shape, np.uint8)
    for p, _ in outlines(v, shape):
        cv2.fillPoly(bld, [np.round(p).astype(np.int32)], 1)
    bld = bld.astype(bool)
    if rng.random() < p_clean:
        return a, b, lab, par
    free = par & ~cv2.dilate(bld.astype(np.uint8), np.ones((15, 15), np.uint8)).astype(bool)
    for _ in range(int(rng.integers(1, 3))):
        kind = rng.choice(["building", "pool", "flat", "gone", "site"], p=[0.34, 0.22, 0.22, 0.14, 0.08])
        paste(kind, a, b, lab, free, bld, donors, sun, rng, mpp)
    return a, b, lab, par


def paste(
    kind: str,
    a: np.ndarray,
    b: np.ndarray,
    lab: np.ndarray,
    free: np.ndarray,
    bld: np.ndarray,
    donors: Cutter | None,
    sun: dict[str, dict[str, float]],
    rng: np.random.Generator,
    mpp: float,
) -> None:
    shape = lab.shape
    tgt, t = (a, "a") if kind == "gone" else (b, "b")
    cls = CLASSES.index(kind)
    if kind in ("building", "gone"):
        if donors is None or not donors.items[t]:
            return
        crop, m = donors.pick(t, rng)
        h, w = m.shape
        attach = kind == "building" and rng.random() < 0.35 and bld.any()
        c = _free_spot(free, max(h, w), rng, near=bld if attach else None)
        if c is None:
            return
        y0, x0 = c[1] - h // 2, c[0] - w // 2
        if y0 < 0 or x0 < 0 or y0 + h > shape[0] or x0 + w > shape[1]:
            return
        full = np.zeros(shape, bool)
        full[y0 : y0 + h, x0 : x0 + w] = m
        src = np.zeros_like(tgt)
        src[y0 : y0 + h, x0 : x0 + w] = crop
        if t == "a":
            src = cv2.GaussianBlur(src, (0, 0), 0.8)
        height_m = rng.uniform(2.5, 4.5) if m.sum() * mpp**2 < 60 else rng.uniform(4, 8)
        sh = _shadow(tgt, full, sun[t], height_m * sun[t].get("k", 0.9) / mpp, rng)
        _blend(tgt, src, _feather(full, 0.8))
        rim = cv2.dilate(full.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool) & ~full
        lab[sh & (lab == 0)] = IGNORE
        lab[rim] = IGNORE
        lab[full] = cls
        free &= ~cv2.dilate(full.astype(np.uint8), np.ones((9, 9), np.uint8)).astype(bool)
        return
    if kind == "pool":
        L, W = rng.uniform(6, 13) / mpp, rng.uniform(3, 6.5) / mpp
        size = int(L + 2.5 / mpp)
        c = _free_spot(free, size, rng)
        if c is None:
            return
        ang = rng.uniform(0, np.pi) if rng.random() < 0.4 else rng.choice([0.0, np.pi / 2])
        shape_k = rng.choice(["rect", "rounded", "kidney"], p=[0.55, 0.25, 0.2])
        surround = rng.random() < 0.6
        if surround:
            sm = _shape_mask(
                shape, c[0], c[1], L + rng.uniform(1.5, 4) / mpp, W + rng.uniform(1.5, 4) / mpp, ang, "rect"
            )
            _blend(b, _texture("pavers" if rng.random() < 0.6 else "gravel", shape, rng, mpp), _feather(sm, 0.7))
            lab[sm] = CLASSES.index("flat")
        cop = _shape_mask(shape, c[0], c[1], L + 0.8 / mpp, W + 0.8 / mpp, ang, shape_k)
        v = rng.uniform(185, 235)
        _blend(b, np.full_like(b, v) * [1, 0.98, 0.93, 0.85], _feather(cop, 0.6))
        m = _shape_mask(shape, c[0], c[1], L, W, ang, shape_k)
        if rng.random() < 0.45:  # open water
            col = np.array([rng.uniform(40, 120), rng.uniform(150, 205), rng.uniform(180, 235), rng.uniform(15, 45)])
        else:  # cover
            covers = [(40, 70, 45, 60), (30, 45, 90, 40), (30, 30, 35, 35), (165, 150, 115, 130), (95, 120, 140, 70)]
            col = np.array(covers[int(rng.integers(len(covers)))], float) * rng.uniform(0.85, 1.15)
        yy = np.linspace(0, 1, shape[0])[:, None, None]
        tex = np.clip(col[None, None, :] * (0.92 + 0.12 * yy) + rng.normal(0, 4, (*shape, 4)), 0, 255)
        _blend(b, tex.astype(np.float32), _feather(m, 0.6))
        lab[cop & ~m] = IGNORE
        lab[m] = cls
        free &= ~cv2.dilate(cop.astype(np.uint8), np.ones((15, 15), np.uint8)).astype(bool)
        return
    if kind == "flat":
        sub = rng.choice(["deck", "patio", "drive"], p=[0.4, 0.3, 0.3])
        L, W = (rng.uniform(3, 8), rng.uniform(2.5, 5)) if sub != "drive" else (rng.uniform(8, 25), rng.uniform(3, 6))
        L, W = L / mpp, W / mpp
        c = _free_spot(free, int(max(L, W) * 0.7), rng, near=bld if sub == "deck" and bld.any() else None)
        if c is None:
            return
        ang = rng.choice([0.0, np.pi / 2]) + rng.normal(0, 0.15)
        m = _shape_mask(shape, c[0], c[1], L, W, ang, "rect") & ~bld
        tex = {"deck": "wood", "patio": "pavers", "drive": rng.choice(["asphalt", "gravel"])}[sub]
        _blend(b, _texture(str(tex), shape, rng, mpp), _feather(m, 0.7))
        if sub == "deck":
            sh = _shadow(b, m, sun["b"], 0.8 / mpp, rng)
            lab[sh & (lab == 0)] = IGNORE
        lab[m] = cls
        free &= ~m
        return
    if kind == "site":
        r = rng.uniform(6, 14) / mpp
        c = _free_spot(free, int(r), rng)
        if c is None:
            return
        m = np.zeros(shape, np.uint8)
        pts = [
            (c[0] + r * rng.uniform(0.6, 1.2) * np.cos(t2), c[1] + r * rng.uniform(0.6, 1.2) * np.sin(t2))
            for t2 in np.linspace(0, 2 * np.pi, 9)[:-1]
        ]
        cv2.fillPoly(m, [np.round(np.array(pts)).astype(np.int32)], 1)
        m = m.astype(bool) & ~bld
        _blend(b, _texture("sand", shape, rng, mpp), _feather(m, 2.0))
        lab[m] = cls
        free &= ~m


def demo(views: list[View], out_dir: str, n: int = 12) -> None:
    """Contact sheet of synthetic pairs, to check realism by eye."""
    from pathlib import Path

    from sun import load_sun

    rng = np.random.default_rng(1)
    donors = Donors(views, 80, rng)
    sun = load_sun()
    tiles = []
    for v in [views[i] for i in rng.choice(len(views), n, replace=False)]:
        a, b, lab, _ = make(v, donors, sun, rng, p_clean=0)
        col = np.zeros((*lab.shape, 3), np.uint8)
        pal = np.array([[0, 0, 0], [255, 0, 0], [0, 160, 255], [255, 200, 0], [255, 0, 255], [0, 255, 0]], np.uint8)
        ok = lab != IGNORE
        col[ok] = pal[lab[ok]]
        row = [cv2.resize(x, (360, 360)) for x in (a[..., :3].astype(np.uint8), b[..., :3].astype(np.uint8), col)]
        tiles.append(np.hstack(row))
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    for i in range(0, len(tiles), 4):
        cv2.imwrite(f"{out_dir}/synth_{i // 4}.jpg", cv2.cvtColor(np.vstack(tiles[i : i + 4]), cv2.COLOR_RGB2BGR))


def stats() -> dict[str, Any]:
    return {"classes": CLASSES}
