"""Checks of a finished build: shard structure, vectors against the source COGs, and cluster search vs exact search.

Search (both sides score the de-quantised int8 vectors by inner product with the unit query, no re-normalisation):
  exact:   score every cell of the region(s), top 50.
  cluster: rank the k centroids by inner product with the query, take clusters in that order until their cells reach
           `frac` of the cells searched (0.2 % / 0.4 %), score only those cells, top 50.
recall@50 = |cluster top 50 ∩ exact top 50| / 50, by cell id. Queries are the vectors of random real cells.
"""

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from earthgrep.aef import DIM
from earthgrep.grid import unpack
from earthgrep.levels import overview_index
from earthgrep_index.clusters.shard import Shard
from earthgrep_index.layerview import dequantise_rows

TOP = 50
GROUP = 1 << 20  # cells per matrix product in exact search


def check_shard(shard: Shard, k: int) -> dict:
    shard.check()
    if shard.k != k:
        raise ValueError(f"offsets list {shard.k} clusters, expected {k}")
    return {"cells": shard.n, "nonempty_clusters": int((shard.counts > 0).sum())}


def random_rows(shard: Shard, n: int, rng: np.random.Generator) -> list[tuple[np.ndarray, int]]:
    """n random cells of the shard as (int8 vector, cell id), uniform over cells."""
    cum = np.cumsum(shard.counts)
    out = []
    for r in rng.choice(shard.n, size=n, replace=False):
        c = int(np.searchsorted(cum, r, side="right"))
        j = int(r - (cum[c - 1] if c else 0))
        vec, ids = shard.cluster(c)
        out.append((np.array(vec[j]), int(ids[j])))
    return out


def check_against_source(rows: list[tuple[np.ndarray, int]], records: list[dict], level_m: int) -> list[dict]:
    """Re-read each cell's 64 values straight from its COG overview (rasterio OVERVIEW_LEVEL, a 1x1 window at the
    cell centre) and compare byte for byte. Independent of the build's own tile reading and cell-id code paths
    except earthgrep.grid.unpack."""
    import rasterio
    from rasterio.windows import Window

    from earthgrep.aef import GDAL_ENV

    out = []
    for vec, cid in rows:
        cell = unpack(cid)
        x, y = cell.centre_xy()
        hit = None
        for rec in records:
            if rec["epsg"] != cell.epsg:
                continue
            a, _, x0, _, e, y0 = rec["transform"]
            xs = sorted([x0, x0 + a * rec["width"]])
            ys = sorted([y0, y0 + e * rec["height"]])
            if xs[0] <= x < xs[1] and ys[0] <= y < ys[1]:
                hit = rec
                break
        if hit is None:
            out.append({"cell_id": cid, "ok": False, "error": "no tile"})
            continue
        with (
            rasterio.Env(**GDAL_ENV),
            rasterio.open(hit["url"], OVERVIEW_LEVEL=overview_index(level_m) - 1) as src,
        ):
            r, c = src.index(x, y)
            src_vec = src.read(window=Window(c, r, 1, 1))[:, 0, 0]  # ty: ignore[too-many-positional-arguments]
        ok = bool((src_vec.astype(np.int8) == vec).all())
        out.append({"cell_id": cid, "tile": hit["tile_id"], "row": r, "col": c, "ok": ok})
    return out


def check_regions(rows: list[tuple[str, int]], states: object) -> dict:
    """Each (region, cell id): is the cell centre inside that state's polygon (US-NONE: inside none)?
    A point-in-polygon cross-check of the rasterized labels on a few cells."""
    from pyproj import Transformer
    from shapely.geometry import Point

    geoms = dict(zip(states.region, states.geometry, strict=True))  # ty: ignore[unresolved-attribute]
    bad = []
    for region, cid in rows:
        cell = unpack(cid)
        lon, lat = Transformer.from_crs(cell.epsg, 4326, always_xy=True).transform(*cell.centre_xy())
        pt = Point(lon, lat)
        ok = geoms[region].contains(pt) if region in geoms else not any(g.contains(pt) for g in geoms.values())
        if not ok:
            bad.append({"region": region, "cell_id": cid, "lon": round(lon, 5), "lat": round(lat, 5)})
    return {"checked": len(rows), "outside_polygon": len(bad), "examples": bad[:10]}


def _scores(vec: np.ndarray, q: np.ndarray) -> np.ndarray:
    return dequantise_rows(vec) @ q.T


def exact_top(shards: list[Shard], q: np.ndarray, threads: int = 64) -> list[tuple[np.ndarray, np.ndarray]]:
    """Exact top-50 (scores, ids) for each query row of q [m, 64] over every cell of the shards (cluster by cluster,
    in parallel threads; numpy releases the GIL in the arithmetic)."""
    m = len(q)
    # groups of consecutive clusters of ~GROUP cells: one matrix product per group, not one per cluster
    tasks: list[tuple[Shard, list[int]]] = []
    for s in shards:
        cur, n = [], 0
        for c in np.flatnonzero(s.counts):
            cur.append(int(c))
            n += int(s.counts[c])
            if n >= GROUP:
                tasks.append((s, cur))
                cur, n = [], 0
        if cur:
            tasks.append((s, cur))

    def run(task: tuple[Shard, list[int]]) -> list[tuple[np.ndarray, np.ndarray]]:
        s, cs = task
        parts = [s.cluster(c) for c in cs]
        vec = np.concatenate([p[0] for p in parts])
        ids = np.concatenate([p[1] for p in parts])
        sc = _scores(vec, q)
        return [_top(sc[:, j], ids) for j in range(m)]

    with ThreadPoolExecutor(threads) as pool:
        parts = list(pool.map(run, tasks))
    final = []
    for j in range(m):
        s = np.concatenate([p[j][0] for p in parts])
        i = np.concatenate([p[j][1] for p in parts])
        final.append(_top(s, i))
    return final


def _top(scores: np.ndarray, ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    if len(scores) > TOP:
        part = np.argpartition(-scores, TOP - 1)[:TOP]
        scores, ids = scores[part], ids[part]
    o = np.argsort(-scores, kind="stable")
    return scores[o], ids[o]


def cluster_search(
    shards: list[Shard], centroids: np.ndarray, q: np.ndarray, frac: float, min_cells: int = 0
) -> tuple[np.ndarray, np.ndarray, int]:
    """Top-50 for one query (q [64]) scanning the best-ranked clusters until they hold max(frac of the shards' cells,
    min_cells) cells ("minimum candidate cells" rule; frac = 1 scans everything, i.e. exact search)."""
    counts = np.sum([s.counts for s in shards], axis=0)
    total = int(counts.sum())
    order = np.argsort(-(centroids @ q))
    cum = np.cumsum(counts[order])
    take = order[: int(np.searchsorted(cum, min(total, max(frac * total, min_cells)))) + 1]
    vecs, idss = [], []
    for s in shards:
        for c in take:
            if s.counts[c]:
                v, i = s.cluster(int(c))
                vecs.append(v)
                idss.append(i)
    v = np.concatenate(vecs)
    i = np.concatenate(idss)
    s, top_ids = _top(_scores(v, q[None, :])[:, 0], i)
    return s, top_ids, len(v)


def recall_table(
    name: str,
    shards: list[Shard],
    centroids: np.ndarray,
    n_queries: int,
    fracs: tuple[float, ...],
    seed: int,
    min_cells: tuple[int, ...] = (),
) -> dict:
    """recall@50 vs exact for scan rules: each fraction in fracs, and each floor in min_cells (frac 0, i.e. keep
    adding clusters until at least that many cells). Same queries for every rule."""
    rng = np.random.default_rng(seed)
    weights = np.array([s.n for s in shards], np.float64)
    picks = rng.choice(len(shards), size=n_queries, p=weights / weights.sum())
    qs = []
    for si in picks:
        vec, _ = random_rows(shards[si], 1, rng)[0]
        f = dequantise_rows(vec[None, :])[0]
        qs.append(f / np.linalg.norm(f))
    q = np.stack(qs).astype(np.float32)
    t0 = time.time()
    exact = exact_top(shards, q)
    exact_s = (time.time() - t0) / n_queries
    res: dict = {
        "region": name,
        "cells": int(sum(s.n for s in shards)),
        "queries": n_queries,
        "exact_s_per_query": round(exact_s, 3),
        "exact_note": f"{n_queries} queries scored together in one parallel pass; time divided by {n_queries}",
    }
    rules = [(f"frac_{f}", f, 0) for f in fracs] + [(f"min_cells_{m}", 0.0, m) for m in min_cells]
    for label, frac, floor in rules:
        recs, lat, scanned = [], [], []
        for j in range(n_queries):
            t1 = time.time()
            _, ids, n = cluster_search(shards, centroids, q[j], frac, floor)
            lat.append(time.time() - t1)
            scanned.append(n)
            recs.append(len(np.intersect1d(ids, exact[j][1])) / TOP)
        res[label] = {
            "recall_mean": round(float(np.mean(recs)), 4),
            "recall_min": round(float(np.min(recs)), 4),
            "latency_ms_median": round(1000 * float(np.median(lat)), 1),
            "latency_ms_max": round(1000 * float(np.max(lat)), 1),
            "cells_scanned_median": int(np.median(scanned)),
        }
    return res


def load_centroids(path: Path, k: int) -> np.ndarray:
    return np.fromfile(path, dtype="<f4").reshape(k, DIM)
