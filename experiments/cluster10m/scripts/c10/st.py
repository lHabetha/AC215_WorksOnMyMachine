"""Shared definitions of the 10 m vs 20 m vs 40 m study (one procedure at every resolution).

Sites: the ranked result cells of a query are merged by single linkage within a class radius (SITE_RADIUS_M from the
class's median OSM object area: < 1 ha -> 50 m, 1-10 ha -> 150 m, > 10 ha -> 300 m) in each UTM zone; a site keeps
its best score and is ranked by it. Linkage runs on a coarse grid of LINK_CELL = max(resolution, radius / 4) metres
(each cell joins its coarse cell; positions move by <= LINK_CELL * 0.71, against the radius): pairwise linkage of
hundreds of thousands of dense 10 m cells would be ~10^9 pairs. Hit: a site's cell footprint (squares of the
resolution, in EPSG:5070) intersects an OSM object of the query's class (points were buffered by 10 m). Sites that
touch an excluded object (the seed's own) are dropped from the ranking. precision@N = share of the top N sites with a
hit; object recall@200 = share of the class's objects in the evaluation area (minus excluded) hit by the top 200.
"""

import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import shapely
from pyproj import Transformer
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from c10.common import DATA

LAYERS = Path("/mnt/data/layers/2024")
LEVELS = (10, 20, 40)
TOP_N = {40: 20_000, 20: 80_000, 10: 320_000}  # the same ground area (32 km2) at every level
TOPS = (50, 200)
TO_ALBERS = Transformer.from_crs(4326, 5070, always_xy=True)
_UTM_TO_ALBERS: dict[int, Transformer] = {}
_WGS_TO_UTM: dict[int, Transformer] = {}


def site_radius(median_area_m2: float) -> float:
    return 50.0 if median_area_m2 < 1e4 else (150.0 if median_area_m2 <= 1e5 else 300.0)


def subset_tiles() -> list[str]:
    return json.loads((DATA / "subset.json").read_text())["tiles"]


def layer(level: int):
    from earthgrep_index.layerview import LayerView

    return LayerView(LAYERS / f"l{level}", subset_tiles())


def locate_many(lay, lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    """Internal ids of the cells under many WGS84 points (-1 outside), LayerView.locate's rule, batched per tile."""
    from earthgrep_index.layerview import internal_ids, utm_zone

    out = np.full(len(lat), -1, np.int64)
    zones = np.array([str(utm_zone(x)) for x in lon])
    for no, m in enumerate(lay.tiles):
        todo = np.flatnonzero((out < 0) & (zones == m.zone[:-1]))
        if not len(todo):
            continue
        tr = _WGS_TO_UTM.setdefault(m.epsg, Transformer.from_crs(4326, m.epsg, always_xy=True))
        x, y = tr.transform(lon[todo], lat[todo])
        inv = ~m.affine
        col = inv.a * np.asarray(x) + inv.b * np.asarray(y) + inv.c
        row = inv.d * np.asarray(x) + inv.e * np.asarray(y) + inv.f
        c, r = np.floor(col).astype(np.int64), np.floor(row).astype(np.int64)
        ok = (r >= 0) & (r < m.height) & (c >= 0) & (c < m.width)
        out[todo[ok]] = internal_ids(no, r[ok] * m.width + c[ok])
    return out


def cell_xy(lay, ids: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """zone, UTM x/y (tile's zone) and EPSG:5070 x/y of the cell centres of internal ids."""
    from earthgrep_index.layerview import split_ids

    tiles, offs = split_ids(ids)
    zone = np.empty(len(ids), object)
    x, y, ax, ay = (np.empty(len(ids)) for _ in range(4))
    for t in np.unique(tiles):
        sel = tiles == t
        m = lay.tiles[int(t)]
        zone[sel] = m.zone
        x[sel], y[sel] = m.cell_xy(offs[sel])
        tr = _UTM_TO_ALBERS.setdefault(m.epsg, Transformer.from_crs(m.epsg, 5070, always_xy=True))
        ax[sel], ay[sel] = tr.transform(x[sel], y[sel])
    return zone, x, y, ax, ay


def sites(zone: np.ndarray, x: np.ndarray, y: np.ndarray, scores: np.ndarray, radius: float, res: float) -> list[np.ndarray]:
    """Cell index arrays of the sites, best site first (see module docstring)."""
    if len(scores) == 0:
        return []
    g = max(res, radius / 4)
    key = np.stack([np.floor(x / g), np.floor(y / g)], 1).astype(np.int64)
    zcode = np.unique(zone, return_inverse=True)[1]
    full = np.concatenate([zcode[:, None], key], 1)
    uniq, inv = np.unique(full, axis=0, return_inverse=True)
    inv = inv.ravel()
    best = np.full(len(uniq), -np.inf)
    np.maximum.at(best, inv, scores)
    cx, cy = (uniq[:, 1] + 0.5) * g, (uniq[:, 2] + 0.5) * g
    rows, cols = [], []
    for z in np.unique(uniq[:, 0]):
        idx = np.flatnonzero(uniq[:, 0] == z)
        pairs = cKDTree(np.c_[cx[idx], cy[idx]]).query_pairs(radius, output_type="ndarray")
        rows.append(idx[pairs[:, 0]])
        cols.append(idx[pairs[:, 1]])
    r = np.concatenate(rows) if rows else np.empty(0, int)
    c = np.concatenate(cols) if cols else np.empty(0, int)
    n = len(uniq)
    _, lab = connected_components(coo_matrix((np.ones(len(r)), (r, c)), shape=(n, n)), directed=False)
    cell_lab = lab[inv]
    site_best = np.full(lab.max() + 1, -np.inf)
    np.maximum.at(site_best, cell_lab, scores)
    order = np.argsort(-site_best, kind="stable")
    members = np.argsort(cell_lab, kind="stable")
    bounds = np.searchsorted(cell_lab[members], np.arange(lab.max() + 2))
    return [members[bounds[s] : bounds[s + 1]] for s in order]


class Truth:
    """OSM objects of the study classes (EPSG:5070), with the subset tile of each object's representative point."""

    def __init__(self) -> None:
        self.objs = gpd.read_parquet(DATA / "osm" / "objects.parquet")
        self.alb = self.objs.to_crs("EPSG:5070")
        self._trees: dict[str, tuple] = {}

    def tree(self, cls: str) -> tuple:
        if cls not in self._trees:
            idx = np.flatnonzero(self.objs["cls"].to_numpy() == cls)
            self._trees[cls] = (shapely.STRtree(self.alb.geometry.to_numpy()[idx]), idx)
        return self._trees[cls]

    def cell_hits(self, cls: str, ax: np.ndarray, ay: np.ndarray, res: float) -> tuple[np.ndarray, np.ndarray]:
        """(cell index, object row) pairs whose cell square intersects an object of the class."""
        tree, idx = self.tree(cls)
        h = res / 2
        boxes = shapely.box(ax - h, ay - h, ax + h, ay + h)
        cell, obj = tree.query(boxes, predicate="intersects")
        return cell, idx[obj]


def evaluate(truth: Truth, cls: str, lay, ids: np.ndarray, scores: np.ndarray, res: float, radius: float,
             exclude: set[int], eval_objs: np.ndarray, tiles_ok: np.ndarray | None = None, cells_top: int = 1000) -> dict:
    """Metrics of one ranked cell list (ids, scores sorted best first). eval_objs: object rows that count for recall
    (already restricted to the evaluation area); tiles_ok: boolean per tile number (None = all)."""
    from earthgrep_index.layerview import split_ids

    if tiles_ok is not None:
        keep = tiles_ok[split_ids(ids)[0]]
        ids, scores = ids[keep], scores[keep]
    if len(ids) == 0:
        return {"sites": 0, "cells": 0, **{f"precision@{t}": None for t in TOPS}, "recall@200": 0.0,
                "cell_precision@1000": None, "_found": [], "_top_sites": []}
    zone, x, y, ax, ay = cell_xy(lay, ids)
    cell, obj = truth.cell_hits(cls, ax, ay, res)
    per_cell: dict[int, set] = {}
    for c, o in zip(cell.tolist(), obj.tolist(), strict=True):
        per_cell.setdefault(c, set()).add(o)
    hit_cell = np.zeros(len(ids), bool)
    for c, os_ in per_cell.items():
        hit_cell[c] = bool(os_ - exclude)
    ranked = []
    for s in sites(zone, x, y, scores, radius, res):
        hits = set().union(*(per_cell.get(int(c), set()) for c in s))
        if hits & exclude:
            continue
        ranked.append((s, hits))
    out = {"sites": len(ranked), "cells": len(ids)}
    for t in TOPS:
        top = ranked[:t]
        out[f"precision@{t}"] = round(sum(bool(h) for _, h in top) / len(top), 4) if top else None
    found = set().union(*(h for _, h in ranked[:200])) if ranked else set()
    denom = len(set(eval_objs.tolist()) - exclude)
    out["recall@200"] = round(len(found & set(eval_objs.tolist())) / denom, 5) if denom else None
    n = min(cells_top, len(ids))
    out["cell_precision@1000"] = round(float(hit_cell[:n].mean()), 4) if n else None
    out["_found"] = sorted(found)
    h = res / 2
    out["_top_sites"] = [
        {"peak": int(ids[s[np.argmax(scores[s])]]), "hit": bool(hs),
         "bbox": [float(ax[s].min() - h), float(ay[s].min() - h), float(ax[s].max() + h), float(ay[s].max() + h)]}
        for s, hs in ranked[:50]
    ]
    return out
