"""Grow and rank objects from a score grid (moved from experiments/first-osm-tests/objects.py and
experiments/first-tests/aef.py; same rules as test 5/6). Distances are in metres so the rules work at any level."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TypedDict

import numpy as np
from scipy import ndimage


@dataclass(frozen=True)
class ObjectRules:
    level_drop: float = 0.05  # cells within this score of the object's peak belong to it
    cut: Callable[[float], float] | None = None  # instead of level_drop: membership threshold as a function of the peak
    close_m: float = 500  # bridge gaps up to this size
    pad_m: float = 1000  # exclusion pad around a taken object
    box_km: float = 10  # max half-size of the search window around a peak


DEFAULT_RULES = ObjectRules()


class Component(TypedDict):
    id: int
    cells: int
    max: float
    mean: float
    r: float  # centroid row/col in grid coordinates
    c: float


class GridObject(TypedDict):
    max: float
    r: int  # peak cell
    c: int
    rows: np.ndarray  # all cells of the object
    cols: np.ndarray
    area_ha: float


def disc(radius_cells: float) -> np.ndarray:
    r = int(np.ceil(radius_cells))
    y, x = np.ogrid[-r : r + 1, -r : r + 1]
    return (x * x + y * y) <= radius_cells**2


def components(scores: np.ndarray, thresh: float, min_cells: int = 1) -> list[Component]:
    """Threshold -> 8-connected components -> ranked by max score (so one big site is one hit)."""
    lab, n = ndimage.label(scores >= thresh, structure=np.ones((3, 3)))
    if n == 0:
        return []
    ids = np.arange(1, n + 1)
    ones = np.ones_like(scores)
    sizes = ndimage.sum(ones, lab, ids)
    maxs = ndimage.maximum(scores, lab, ids)
    means = ndimage.mean(scores, lab, ids)
    cents = ndimage.center_of_mass(ones, lab, ids)
    comps = [
        Component(id=int(i), cells=int(s), max=float(mx), mean=float(me), r=float(cr), c=float(cc))
        for i, s, mx, me, (cr, cc) in zip(ids, sizes, maxs, means, cents, strict=True)
        if s >= min_cells
    ]
    comps.sort(key=lambda d: -d["max"])
    return comps


def grow_object(
    mask: np.ndarray, r: int, c: int, close_cells: float, box_cells: int
) -> tuple[np.ndarray, tuple[int, int]]:
    """Connected object containing (r, c) in a boolean grid after bridging gaps of close_cells.
    Returns (cells: bool window of undilated mask cells, (r0, c0) window offset)."""
    H, W = mask.shape
    r0, r1 = max(r - box_cells, 0), min(r + box_cells + 1, H)
    c0, c1 = max(c - box_cells, 0), min(c + box_cells + 1, W)
    win = mask[r0:r1, c0:c1]
    if not win[r - r0, c - c0]:
        raise ValueError("seed cell is not in the mask")
    dil = ndimage.binary_dilation(win, structure=disc(close_cells))
    lab, _ = ndimage.label(dil, structure=np.ones((3, 3)))
    return win & (lab == lab[r - r0, c - c0]), (r0, c0)


def _paint_padded(target: np.ndarray, cells: np.ndarray, off: tuple[int, int], value: float, pad_cells: int) -> None:
    r0, c0 = off
    h, w = cells.shape
    H, W = target.shape
    R0, C0 = max(r0 - pad_cells, 0), max(c0 - pad_cells, 0)
    R1, C1 = min(r0 + h + pad_cells, H), min(c0 + w + pad_cells, W)
    big = np.zeros((R1 - R0, C1 - C0), bool)
    big[r0 - R0 : r0 - R0 + h, c0 - C0 : c0 - C0 + w] = cells
    big = ndimage.binary_dilation(big, structure=disc(pad_cells))
    target[R0:R1, C0:C1][big] = value


def iter_objects(grid: np.ndarray, n: int, cell_m: float, rules: ObjectRules = DEFAULT_RULES) -> Iterator[GridObject]:
    """Greedy object ranking on a (H, W) float grid (-inf = unavailable). Yields dicts with rows/cols arrays.
    Mutates grid (removes each object plus its pad)."""
    close_c = rules.close_m / cell_m
    pad_c = int(rules.pad_m / cell_m) + 1
    box_c = int(rules.box_km * 1000 / cell_m)
    W = grid.shape[1]
    for _ in range(n):
        k = int(grid.argmax())
        v = float(grid.flat[k])
        if not np.isfinite(v):
            return
        r, c = divmod(k, W)
        floor = v - rules.level_drop if rules.cut is None else min(v, rules.cut(v))
        cells, off = grow_object(grid >= floor, r, c, close_c, box_c)
        rr, cc = np.nonzero(cells)
        yield GridObject(max=v, r=r, c=c, rows=rr + off[0], cols=cc + off[1], area_ha=len(rr) * cell_m**2 / 1e4)
        _paint_padded(grid, cells, off, -np.inf, pad_c)
