"""Before/after pictures of parcels, for labelling and for the vision models: 2023 left, 2025 right, the same
ground, aligned, with the parcel boundary.

    python sheets.py <ids.txt: one LOC_ID per line> <output dir> [pairs per sheet]
"""

import sys
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path

import cv2
import geopandas as gpd
import numpy as np

import photos

BASE = "/nvme/base"
PAD_M, MIN_M, MAX_M = 6.0, 40.0, 150.0


@lru_cache(maxsize=1)
def parcels() -> gpd.GeoDataFrame:
    return gpd.read_parquet(f"{BASE}/parcels.parquet").set_index("LOC_ID")


@lru_cache(maxsize=1)
def structures() -> gpd.GeoDataFrame:
    return gpd.read_parquet(f"{BASE}/structures.parquet")


def window(loc: str) -> tuple[float, float, float, float]:
    """The square to look at: the whole parcel, or on a large parcel the 150 m around its buildings."""
    g = parcels().geometry.loc[loc]
    l, b, r, t = g.bounds
    side = max(r - l, t - b) + 2 * PAD_M
    cx, cy = (l + r) / 2, (b + t) / 2
    if side > MAX_M:
        s = structures()
        hit = s.iloc[s.sindex.query(g, predicate="intersects")]
        if len(hit):
            big = hit.geometry.iloc[int(np.argmax(hit.geometry.area))].centroid
            cx, cy = big.x, big.y
        else:
            p = g.representative_point()
            cx, cy = p.x, p.y
    h = min(max(side, MIN_M), MAX_M) / 2
    return cx - h, cy - h, cx + h, cy + h


def draw(img: np.ndarray, geom, bounds, color=(255, 214, 0), width: int = 2) -> np.ndarray:
    l, b, r, t = bounds
    k = img.shape[1] / (r - l)
    for poly in getattr(geom, "geoms", [geom]):
        if poly.geom_type != "Polygon":
            continue
        for ring in [poly.exterior, *poly.interiors]:
            xy = np.array(ring.coords)[:, :2]
            p = np.stack([(xy[:, 0] - l) * k, (t - xy[:, 1]) * k], 1)
            cv2.polylines(img, [np.round(p * 8).astype(np.int32)], True, color, width, cv2.LINE_AA, shift=3)
    return img


def render(loc: str, px: int = 640, outline: bool = True, bounds=None):
    """(2023, 2025, info): RGB squares of px pixels."""
    w = photos.snap(bounds or window(loc))
    old, new, sh = photos.pair(w)
    out = []
    for a in (old, new):
        a = cv2.resize(a[..., :3], (px, px), interpolation=cv2.INTER_AREA if a.shape[0] > px else cv2.INTER_CUBIC)
        out.append(draw(a.copy(), parcels().geometry.loc[loc], w) if outline else a)
    return out[0], out[1], {"bounds": w, "shift_m": sh}


def _cell(job):
    i, loc, px = job
    a, b, info = render(loc, px)
    c = np.hstack([a, np.full((px, 6, 3), 255, np.uint8), b])
    bar = np.zeros((26, c.shape[1], 3), np.uint8)
    side = info["bounds"][2] - info["bounds"][0]
    txt = f"#{i}  {loc}  {side:.0f} m wide   2023 | 2025"
    cv2.putText(bar, txt, (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
    return np.vstack([bar, c])


def main(ids: str, out: str, per: int = 4, px: int = 480) -> None:
    Path(out).mkdir(parents=True, exist_ok=True)
    locs = Path(ids).read_text().split()
    with ProcessPoolExecutor(24) as ex:
        cells = list(ex.map(_cell, [(i, loc, px) for i, loc in enumerate(locs)]))
    for k in range(0, len(cells), per):
        part = cells[k : k + per]
        part += [np.zeros_like(part[0])] * (per - len(part))
        rows = [np.hstack(part[j : j + 2]) for j in range(0, per, 2)]
        img = cv2.cvtColor(np.vstack(rows), cv2.COLOR_RGB2BGR)
        cv2.imwrite(f"{out}/sheet_{k // per:03d}.jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])
    print(len(locs), "parcels,", (len(cells) + per - 1) // per, "sheets")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 4)
