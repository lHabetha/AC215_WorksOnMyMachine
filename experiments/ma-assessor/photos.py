"""Aligned 2023/2025 photo windows from the common 15 cm grid that prep_tiles.py wrote (EPSG:6348, RGBN uint8).

read(year, bounds) mosaics the 1,500 m tiles. shift() measures the rest offset between the two flights around one
parcel (both are orthophotos, but off by a few pixels, and roofs lean differently): phase correlation on gradient
images, so brightness does not matter. pair() returns both years on the 2025 grid with that offset removed.
"""

import os
from functools import lru_cache

import cv2
import numpy as np
import rasterio
from rasterio.windows import Window

PAIR = os.environ.get("MA_PAIR", "/nvme/pair")
RES, T, N = 0.15, 1500, 10000
MAX_SHIFT_M = 2.0  # a larger measured offset is a failed match, not a real one


def tile_name(x0: int, y0: int) -> str:
    """MassGIS/USNG tile name of the 1,500 m tile with this lower left corner."""
    e, n = ("C", x0 - 300000) if x0 < 400000 else ("D", x0 - 400000)
    f, m = ("F", y0 - 4500000) if y0 < 4600000 else ("G", y0 - 4600000)
    return f"19T{e}{f}{n // 100:03d}{m // 100:03d}"


@lru_cache(maxsize=24)
def _open(path: str):
    return rasterio.open(path) if os.path.exists(path) else None


@lru_cache(maxsize=1)
def _origin() -> tuple[int, int]:
    """The tiles' lattice offset (the corners are multiples of 1,500 m plus this), from any tile on disk."""
    name = next(f for f in sorted(os.listdir(PAIR)) if f.endswith("_2023.tif"))
    with rasterio.open(f"{PAIR}/{name}") as d:
        return int(d.bounds.left) % T, int(d.bounds.bottom) % T


def snap(bounds: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    """Bounds moved out to whole pixels of the grid."""
    l, b, r, t = bounds
    f = lambda v, up: (np.ceil(v / RES - 1e-6) if up else np.floor(v / RES + 1e-6)) * RES  # noqa: E731
    return float(f(l, 0)), float(f(b, 0)), float(f(r, 1)), float(f(t, 1))


def read(year: int, bounds: tuple[float, float, float, float]) -> np.ndarray:
    """(h, w, 4) uint8 RGBN of the bounds (snapped); zeros where there is no photo."""
    l, b, r, t = snap(bounds)
    w, h = round((r - l) / RES), round((t - b) / RES)
    out = np.zeros((h, w, 4), np.uint8)
    ox, oy = _origin()
    for x0 in range(int((l - ox) // T) * T + ox, int(np.ceil(r)), T):
        for y0 in range(int((b - oy) // T) * T + oy, int(np.ceil(t)), T):
            d = _open(f"{PAIR}/{tile_name(x0, y0)}_{year}.tif")
            if d is None:
                continue
            c0, r0 = round((l - x0) / RES), round((y0 + T - t) / RES)  # the window's corner in tile pixels
            cs, rs = max(0, c0), max(0, r0)
            ce, re_ = min(N, c0 + w), min(N, r0 + h)
            if ce <= cs or re_ <= rs:
                continue
            a = d.read(window=Window(cs, rs, ce - cs, re_ - rs))
            out[rs - r0 : re_ - r0, cs - c0 : ce - c0] = np.moveaxis(a, 0, -1)
    return out


def _grad(a: np.ndarray) -> np.ndarray:
    g = cv2.GaussianBlur(cv2.cvtColor(a[..., :3], cv2.COLOR_RGB2GRAY).astype(np.float32), (0, 0), 1.2)
    m = np.hypot(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1))
    return np.minimum(m, np.percentile(m, 98))


def shift(old: np.ndarray, new: np.ndarray) -> tuple[float, float, float]:
    """(dx, dy) pixels that move `old` onto `new`, and the match strength; (0, 0, strength) if it is not credible."""
    a, b = _grad(old), _grad(new)
    win = cv2.createHanningWindow((a.shape[1], a.shape[0]), cv2.CV_32F)
    (dx, dy), resp = cv2.phaseCorrelate(a, b, win)
    if resp < 0.03 or np.hypot(dx, dy) * RES > MAX_SHIFT_M:
        return 0.0, 0.0, float(resp)
    return float(dx), float(dy), float(resp)


def pair(bounds: tuple[float, float, float, float], align: bool = True):
    """(2023 moved onto 2025, 2025, (dx_m, dy_m, strength)) as RGBN arrays of the same shape."""
    pad = 4.0
    l, b, r, t = snap(bounds)
    L, B, R, TT = snap((l - pad, b - pad, r + pad, t + pad))
    o, n = read(2023, (L, B, R, TT)), read(2025, (L, B, R, TT))
    dx, dy, s = shift(o, n) if align and o.any() and n.any() else (0.0, 0.0, 0.0)
    if dx or dy:
        m = np.float32([[1, 0, dx], [0, 1, dy]])
        o = cv2.warpAffine(o, m, (o.shape[1], o.shape[0]), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    c, rr = round((l - L) / RES), round((TT - t) / RES)
    w, h = round((r - l) / RES), round((t - b) / RES)
    return o[rr : rr + h, c : c + w], n[rr : rr + h, c : c + w], (dx * RES, -dy * RES, s)
