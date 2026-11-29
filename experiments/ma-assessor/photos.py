"""Aligned 2023/2025 photo windows from the common 15 cm grid that prep_tiles.py wrote (EPSG:6348, RGBN uint8).

read(year, bounds) mosaics the 1,500 m tiles. shift() gives the small offset between the two flights at a point, from
the smooth map of shift_field.py (an offset measured per property is wrong: the shadows fool it). pair() returns both
years on the 2025 grid with that offset removed. Roofs still lean differently: that is not an offset.
"""

import os

os.environ.setdefault("GDAL_CACHEMAX", "128")  # MB per process: the default is 5 % of the RAM, times 60 workers
from functools import lru_cache  # noqa: E402

import cv2
import numpy as np
import rasterio
from rasterio.windows import Window

cv2.setNumThreads(1)  # every job runs one process per core
PAIR = os.environ.get("MA_PAIR", "/nvme/pair")
RES, T, N = 0.15, 1500, 10000
FINE = os.environ.get("MA_FINE", "/nvme/fine")
FIELD = os.environ.get("MA_FIELD", "/nvme/base/shift_field.npz")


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


@lru_cache(maxsize=1)
def _field():
    """(tree, offsets in metres) of shift_field.py."""
    from scipy.spatial import cKDTree

    f = np.load(FIELD)
    return cKDTree(np.stack([f["x"], f["y"]], 1)), np.stack([f["dx"], f["dy"]], 1)


def shift(x: float, y: float) -> tuple[float, float]:
    """(dx, dy) in metres (y up) that move the 2023 photo onto the 2025 one around this point: the distance weighted
    mean of the four nearest points of the offset map."""
    tree, off = _field()
    d, i = tree.query((x, y), k=4)
    w = 1.0 / (d + 50.0)
    dx, dy = (off[i] * w[:, None]).sum(0) / w.sum()
    return float(dx), float(dy)


def pair(bounds: tuple[float, float, float, float], align: bool = True):
    """(2023 moved onto 2025, 2025, (dx_m, dy_m)) as RGBN arrays of the same shape."""
    pad = 4.0
    l, b, r, t = snap(bounds)
    L, B, R, TT = snap((l - pad, b - pad, r + pad, t + pad))
    o, n = read(2023, (L, B, R, TT)), read(2025, (L, B, R, TT))
    sx, sy = shift((l + r) / 2, (b + t) / 2) if align else (0.0, 0.0)
    if sx or sy:
        m = np.float32([[1, 0, sx / RES], [0, 1, -sy / RES]])
        o = cv2.warpAffine(o, m, (o.shape[1], o.shape[0]), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    c, rr = round((l - L) / RES), round((TT - t) / RES)
    w, h = round((r - l) / RES), round((t - b) / RES)
    return o[rr : rr + h, c : c + w], n[rr : rr + h, c : c + w], (sx, sy)


def read_fine(bounds: tuple[float, float, float, float]) -> np.ndarray | None:
    """(2h, 2w, 3) uint8 RGB of the 2025 photo at 7.5 cm for the snapped bounds; None where a tile is missing."""
    l, b, r, t = snap(bounds)
    res, n = RES / 2, 2 * N
    w, h = round((r - l) / res), round((t - b) / res)
    out = np.zeros((h, w, 3), np.uint8)
    ox, oy = _origin()
    for x0 in range(int((l - ox) // T) * T + ox, int(np.ceil(r)), T):
        for y0 in range(int((b - oy) // T) * T + oy, int(np.ceil(t)), T):
            d = _open(f"{FINE}/{tile_name(x0, y0)}.tif")
            if d is None:
                return None
            c0, r0 = round((l - x0) / res), round((y0 + T - t) / res)
            cs, rs, ce, re_ = max(0, c0), max(0, r0), min(n, c0 + w), min(n, r0 + h)
            if ce > cs and re_ > rs:
                a = d.read(window=Window(cs, rs, ce - cs, re_ - rs))
                out[rs - r0 : re_ - r0, cs - c0 : ce - c0] = np.moveaxis(a, 0, -1)
    return out


def pair_rgb(bounds: tuple[float, float, float, float], px: int) -> tuple[np.ndarray, np.ndarray, tuple[float, float]]:
    """(2023, 2025, shift) as RGB pictures of px pixels: 2023 from its 15 cm, 2025 from its 7.5 cm where there is."""
    o, n, sh = pair(bounds)
    f = read_fine(bounds)
    new = f if f is not None and f.any() else n[..., :3]

    def fit(a: np.ndarray) -> np.ndarray:
        a = np.ascontiguousarray(a)
        return cv2.resize(a, (px, px), interpolation=cv2.INTER_AREA if a.shape[0] > px else cv2.INTER_LANCZOS4)

    return fit(o[..., :3]), fit(new), sh
