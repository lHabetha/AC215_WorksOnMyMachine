"""Atlas core: concepts, positives, background, vectors, probes and evaluation, shared by P2-P5.

Evaluation (TEST tiles only, exact search):
- OBJECT concepts: the ranked cells are merged into sites (st.sites, radius = the concept's radius_m); a site hits when
  one of its cell squares intersects a TEST object of the concept (polygons; points buffered by point_buffer_m).
  precision@50 / @200 over sites; AP@1000 = average precision over the top 1,000 sites (mean of precision@i over the
  hit ranks i, divided by the number of hits there); object recall@200 / @1000 only for concepts with < 1,000 TEST
  objects (the share of them hit by the top 200 / 1,000 sites).
- LANDCOVER concepts: cell precision@1,000 / @10,000 (a top cell is a hit when its centre has the class: raster class
  for CDL / NLCD, inside a concept polygon for OSM), and AP on a stratified TEST sample (the concept's TEST positive
  samples vs the TEST background sample).
OSM-based precision is a LOWER BOUND: real but unmapped objects count as misses.
Probes (M5/M6): class-balanced L2 logistic regression on unit vectors (scipy L-BFGS), C chosen on VAL by AP; the
direction w is normalised, so ranking by w . x over unit x is ranking by cosine with w (index-compatible).
"""

import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from scipy.optimize import minimize

from c10.common import DATA

LAB = DATA / "labels"
LEVELS = (10, 20, 40, 80, 160)
TOPK = {10: 320_000, 20: 80_000, 40: 20_000, 80: 5_000, 160: 1_250}  # 32 km2 of ground at every level
C_GRID = (0.01, 0.1, 1.0, 10.0)
N_NEG = 200_000
SCALE = 1 / 127.5**2


def safe(cid: str) -> str:
    return cid.replace(":", "__").replace("=", "_").replace("/", "_").replace(" ", "_")


def concepts() -> list[dict]:
    return json.loads((LAB / "concepts.json").read_text())["concepts"]


def tiles_of(split: str, side: str | None = None) -> list[int]:
    tiles = json.loads((LAB / "splits.json").read_text())["tiles"]
    return [i for i, t in enumerate(tiles) if (t["split"] == split if split else True) and (side is None or t["side"] == side)]


def unit(v8: np.ndarray) -> np.ndarray:
    f = np.asarray(v8, np.float64)
    f = (f / 127.5) ** 2 * np.sign(f)
    n = np.linalg.norm(f, axis=1, keepdims=True)
    return f / np.where(n > 0, n, 1)


_RES: dict = {}


def gather(level: int, ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """int8 vectors of internal ids at a level and a mask of the valid ones (outside / masked -> False)."""
    ids = np.asarray(ids, np.int64)
    ok = ids >= 0
    out = np.zeros((len(ids), 64), np.int8)
    if not ok.any():
        return out, ok
    if level == 10:
        from c10.st import layer

        if "lay10" not in _RES:
            _RES["lay10"] = layer(10)
        out[ok] = _RES["lay10"].gather(ids[ok])
    else:
        from c10.fastexact import resident_dir

        if level not in _RES:
            d = resident_dir(level)
            _RES[level] = (np.load(d / "ids.npy", mmap_mode="r"), np.load(d / "vectors.npy", mmap_mode="r"))
        rid, rvec = _RES[level]
        pos = np.searchsorted(rid, ids[ok])
        pos = np.minimum(pos, len(rid) - 1)
        hit = np.asarray(rid[pos]) == ids[ok]
        sub = np.flatnonzero(ok)
        ok[sub[~hit]] = False  # not a valid cell at this level
        order = np.argsort(pos[hit])
        rows = np.empty((hit.sum(), 64), np.int8)
        rows[order] = np.asarray(rvec[pos[hit][order]])
        out[sub[hit]] = rows
    ok &= out[:, 0] != -128
    return out, ok


def positives(c: dict) -> pd.DataFrame:
    return pd.read_parquet(LAB / "pos" / f"{safe(c['id'])}.parquet")


def train_rows(c: dict, pos: pd.DataFrame, split: str = "train", all_objects: bool = False) -> pd.DataFrame:
    """POINT RULE: polygon samples only, unless the concept is point-dominated (or all_objects is asked for)."""
    p = pos[pos["split"] == split]
    if c["source"] in ("cdl", "nlcd") or all_objects or c.get("point_dominated"):
        return p
    return p[p["kind"] == "poly"]


_BG: dict = {}


def background(level: int, split: str) -> dict:
    k = (level, split)
    if k not in _BG:
        z = np.load(LAB / f"bg-l{level}-{split}.npz")
        _BG[k] = {n: z[n] for n in z.files}
    return _BG[k]


class Truth:
    """Labels of one concept: object geometries (EPSG:5070) or a raster / polygon landcover test."""

    def __init__(self, c: dict, objs: gpd.GeoDataFrame | None = None) -> None:
        self.c = c
        if c["source"] in ("cdl", "nlcd"):
            meta = json.loads((LAB / f"raster-{c['source']}.json").read_text())
            self.raster = np.load(LAB / f"raster-{c['source']}.npy", mmap_mode="r")
            self.rmeta = meta
            self.geoms = None
            return
        if objs is None:
            objs = gpd.read_parquet(LAB / "objects.parquet", filters=[("concept", "==", c["id"])])
        o = objs[objs["concept"] == c["id"]].to_crs("EPSG:5070")
        g = o.geometry.to_numpy().copy()
        pt = o["from_point"].to_numpy()
        g[pt] = shapely.buffer(g[pt], c.get("point_buffer_m") or 25.0, quad_segs=4)
        self.geoms = g
        self.split = o["split"].to_numpy()
        self.objs = o
        self.tree = shapely.STRtree(g)

    def raster_class(self, ax: np.ndarray, ay: np.ndarray) -> np.ndarray:
        a, _, c0, _, e, f0 = self.rmeta["transform"]
        col = ((ax - c0) / a).astype(np.int64)
        row = ((ay - f0) / e).astype(np.int64)
        ok = (row >= 0) & (row < self.rmeta["height"]) & (col >= 0) & (col < self.rmeta["width"])
        out = np.zeros(len(ax), np.uint8)
        idx = np.flatnonzero(ok)
        order = np.argsort(row[idx])
        out[idx[order]] = self.raster[row[idx][order], col[idx][order]]
        return out

    def point_positive(self, ax: np.ndarray, ay: np.ndarray) -> np.ndarray:
        """Is a point (cell centre) a positive of the concept (any split)?"""
        if self.geoms is None:
            return self.raster_class(ax, ay) == self.c["code"]
        hit, _ = self.tree.query(shapely.points(ax, ay), predicate="intersects")
        out = np.zeros(len(ax), bool)
        out[np.unique(hit)] = True
        return out


def fit_probe(xp: np.ndarray, xn: np.ndarray, C: float, wn: np.ndarray | None = None) -> np.ndarray:
    """Class-balanced L2 logistic regression; returns the unit direction w (64,)."""
    x = np.vstack([xp, xn])
    y = np.r_[np.ones(len(xp)), -np.ones(len(xn))]
    w_s = np.r_[np.full(len(xp), 0.5 / len(xp)), (wn if wn is not None else np.full(len(xn), 1.0)) * (0.5 / len(xn))]

    def f(theta: np.ndarray) -> tuple[float, np.ndarray]:
        w, b = theta[:-1], theta[-1]
        m = y * (x @ w + b)
        loss = np.logaddexp(0, -m)
        g = -y * w_s / (1 + np.exp(np.clip(m, -50, 50)))
        val = float(w_s @ loss + (w @ w) / (2 * C * len(x)))
        grad = np.r_[x.T @ g + w / (C * len(x)), g.sum()]
        return val, grad

    r = minimize(f, np.zeros(x.shape[1] + 1), jac=True, method="L-BFGS-B", options={"maxiter": 500})
    w = r.x[:-1]
    return w / np.linalg.norm(w)


def ap_score(scores: np.ndarray, labels: np.ndarray) -> float | None:
    if labels.sum() == 0:
        return None
    o = np.argsort(-scores, kind="stable")
    lab = labels[o]
    hits = np.cumsum(lab)
    prec = hits / np.arange(1, len(lab) + 1)
    return float(prec[lab].mean())


def site_hits(c: dict, truth: Truth, level: int, zone, x, y, ax, ay, scores: np.ndarray) -> list[tuple[np.ndarray, set]]:
    """Sites of a ranked cell list (best first) with the TEST objects each one hits."""
    from c10.st import sites

    h = level / 2
    cell, obj = truth.tree.query(shapely.box(ax - h, ay - h, ax + h, ay + h), predicate="intersects")
    test = truth.split[obj] == "test"
    cell, obj = cell[test], obj[test]
    per_cell: dict[int, set] = {}
    for ci, oi in zip(cell.tolist(), obj.tolist(), strict=True):
        per_cell.setdefault(ci, set()).add(oi)
    return [(s, set().union(*(per_cell.get(int(i), set()) for i in s))) for s in sites(zone, x, y, scores, c["radius_m"], level)]


def evaluate(c: dict, truth: Truth, level: int, ids: np.ndarray, scores: np.ndarray, lay=None) -> dict:
    """Metrics of one ranked TEST list (ids sorted by score, -1 padding removed)."""
    from c10.st import cell_xy, layer

    keep = ids >= 0
    ids, scores = ids[keep], scores[keep]
    lay = lay or layer(level)
    if not len(ids):
        return {"cells": 0}
    zone, x, y, ax, ay = cell_xy(lay, ids)
    if c["type"] == "landcover":
        lab = truth.point_positive(ax, ay)
        return {"cells": len(ids), "cell_precision@1000": round(float(lab[:1000].mean()), 4),
                "cell_precision@10000": round(float(lab[:10000].mean()), 4) if len(lab) >= 10000 else None}
    ranked = [h for _, h in site_hits(c, truth, level, zone, x, y, ax, ay, scores)]
    hit = np.array([bool(r) for r in ranked[:1000]])
    out = {"cells": len(ids), "sites": len(ranked)}
    for t in (50, 200):
        out[f"precision@{t}"] = round(float(hit[:t].mean()), 4) if len(hit) else None
    if hit.any():
        prec = np.cumsum(hit) / np.arange(1, len(hit) + 1)
        out["ap@1000"] = round(float(prec[hit].mean()), 4)
    else:
        out["ap@1000"] = 0.0
    n_test = int((truth.split == "test").sum())
    out["test_objects"] = n_test
    if n_test < 1000:
        for t in (200, 1000):
            found = set().union(*ranked[:t]) if ranked else set()
            out[f"recall@{t}"] = round(len(found) / n_test, 4) if n_test else None
    return out


_NEG_OK: dict = {}


def landcover_ap(c: dict, truth: Truth, level: int, q: np.ndarray, pos: pd.DataFrame) -> float | None:
    """AP of one query on the stratified TEST sample (TEST positive samples vs the TEST background sample)."""
    tp = pos[pos["split"] == "test"]
    v, ok = gather(level, tp[f"id{level}"].to_numpy())
    bg = background(level, "test")
    k = (c["id"], level)
    if k not in _NEG_OK:
        _NEG_OK[k] = ~truth.point_positive(bg["ax"].astype(np.float64), bg["ay"].astype(np.float64))
    neg_ok = _NEG_OK[k]
    xs = np.vstack([unit(v[ok]), unit(bg["vec"][neg_ok])])
    lab = np.r_[np.ones(ok.sum(), bool), np.zeros(neg_ok.sum(), bool)]
    return ap_score(xs @ q, lab)


def write_result(level: int, tag: str, c: dict, rows: list[dict]) -> Path:
    out = DATA / "results" / tag / f"l{level}" / f"{safe(c['id'])}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"concept": c["id"], "level": level, "rows": rows}))
    return out
