"""Atlas P2, large-object experiment: is one 10 m pixel too specific a representative of a large object?

    python -m c10.atlaslo --batch 0 --size 6

For every OBJECT concept with median polygon area >= 1 ha, N_SEEDS TRAIN polygon objects (fixed seed); per seed:
  a  10 m: the seed pixel (cell under the representative point)
  b  10 m: mean of the n x n neighbourhood of the seed pixel (n = 2, 4, 8, 16; valid cells only)
  c  10 m: mean of the seed object's cells (cell centres inside the polygon, at most OBJ_CELLS)
  d  20 / 40 / 80 / 160 m: the single cell under the representative point
  e  40 m: mean of the seed object's 40 m cells
Each query is searched exactly on the TEST tiles at its level; precision@50 / @200 over sites (atlascore.evaluate).
Per concept and variant: mean over seeds with a bootstrap 95 % CI (BOOT resamples of the seeds).
Output DATA/results/lo/<concept>.json.
"""

import argparse
import json

import geopandas as gpd
import numpy as np
import shapely
from pyproj import Transformer

from c10.atlascore import TOPK, Truth, concepts, evaluate, gather, positives, safe, tiles_of, unit
from c10.common import DATA, log, upload

N_SEEDS = 20
OBJ_CELLS = 20_000
BOOT = 1000
NEIGH = (2, 4, 8, 16)


def object_cells(lay, geom_alb, level: int, rep_id: int) -> np.ndarray:
    """Internal ids of the cells whose centre lies inside the polygon (tile of the seed cell; capped)."""
    from earthgrep_index.layerview import split_ids

    t = int(split_ids(np.array([rep_id]))[0][0])
    m = lay.tiles[t]
    to_utm = Transformer.from_crs(5070, m.epsg, always_xy=True)
    poly = shapely.transform(geom_alb, lambda xy: np.column_stack(to_utm.transform(xy[:, 0], xy[:, 1])))
    a, _, x0, _, e, y0 = m.transform
    minx, miny, maxx, maxy = poly.bounds
    c0, c1 = sorted(((minx - x0) / a, (maxx - x0) / a))
    r0, r1 = sorted(((miny - y0) / e, (maxy - y0) / e))
    cols = np.arange(max(0, int(c0)), min(m.width, int(c1) + 1))
    rows = np.arange(max(0, int(r0)), min(m.height, int(r1) + 1))
    if not len(cols) or not len(rows):
        return np.array([rep_id])
    rr, cc = np.meshgrid(rows, cols, indexing="ij")
    xs, ys = x0 + (cc.ravel() + 0.5) * a, y0 + (rr.ravel() + 0.5) * e
    inside = shapely.contains_xy(poly, xs, ys)
    offs = (rr.ravel() * m.width + cc.ravel())[inside]
    if len(offs) > OBJ_CELLS:
        offs = np.random.default_rng(0).choice(offs, OBJ_CELLS, replace=False)
    return (np.int64(t) << 32) | offs if len(offs) else np.array([rep_id])


def neighbourhood(lay, rep_id: int, n: int) -> np.ndarray:
    from earthgrep_index.layerview import split_ids

    t, o = (int(v[0]) for v in split_ids(np.array([rep_id])))
    m = lay.tiles[t]
    r, c = divmod(o, m.width)
    rs = np.clip(np.arange(r - n // 2, r - n // 2 + n), 0, m.height - 1)
    cs = np.clip(np.arange(c - n // 2, c - n // 2 + n), 0, m.width - 1)
    rr, cc = np.meshgrid(rs, cs, indexing="ij")
    return (np.int64(t) << 32) | np.unique(rr.ravel() * m.width + cc.ravel())


def mean_unit(level: int, ids: np.ndarray) -> np.ndarray | None:
    v, ok = gather(level, ids)
    if not ok.any():
        return None
    m = unit(v[ok]).mean(0)
    return m / np.linalg.norm(m)


G: dict = {}


def build(ci: int) -> list[tuple[int, dict, np.ndarray]]:
    """Worker: the variant queries of one concept's seeds, as (level, meta, vector)."""
    c = G["batch"][ci]
    lays, alb = G["lays"], G["alb"]
    rng = np.random.default_rng(99 + ci)
    pos = positives(c)
    rep = pos[(pos["split"] == "train") & pos["rep"] & (pos["kind"] == "poly")]
    rep = rep.sample(n=min(len(rep), 3 * N_SEEDS), random_state=int(rng.integers(1 << 30)))
    out, n_ok = [], 0
    for _, r in rep.iterrows():
        if n_ok == N_SEEDS:
            break
        v10, ok = gather(10, np.array([r["id10"]]))
        if not ok[0]:
            continue
        seed = {"concept": c["id"], "seed": n_ok, "obj": int(r["obj"])}
        q = {"a_10m_pixel": (10, unit(v10)[0])}
        for n in NEIGH:
            q[f"b_10m_{n}x{n}"] = (10, mean_unit(10, neighbourhood(lays[10], int(r["id10"]), n)))
        g = alb.geometry.iloc[int(r["obj"])]
        q["c_10m_object"] = (10, mean_unit(10, object_cells(lays[10], g, 10, int(r["id10"]))))
        for lv in (20, 40, 80, 160):
            vv, okk = gather(lv, np.array([r[f"id{lv}"]]))
            q[f"d_{lv}m_cell"] = (lv, unit(vv)[0] if okk[0] else None)
        q["e_40m_object"] = (40, mean_unit(40, object_cells(lays[40], g, 40, int(r["id40"]))) if r["id40"] >= 0 else None)
        for name, (lv, vec) in q.items():
            if vec is not None:
                out.append((lv, seed | {"variant": name}, vec.astype(np.float32)))
        n_ok += 1
    return out


def main() -> None:
    from multiprocessing import get_context

    from c10.fastexact import search_level
    from c10.st import layer

    p = argparse.ArgumentParser()
    p.add_argument("--batch", type=int, required=True)
    p.add_argument("--size", type=int, required=True)
    args = p.parse_args()
    big = [c for c in concepts() if c["type"] == "object" and (c.get("median_area_m2") or 0) >= 1e4
           and not c.get("point_dominated")]
    batch = big[args.batch * args.size : (args.batch + 1) * args.size]
    lays = {lv: layer(lv) for lv in (10, 20, 40, 80, 160)}
    objs = gpd.read_parquet(DATA / "labels" / "objects.parquet")
    alb = objs.to_crs("EPSG:5070")
    G.update(batch=batch, lays=lays, alb=alb)
    per_level: dict[int, list] = {lv: [] for lv in lays}
    with get_context("fork").Pool(max(1, len(batch))) as pool:
        for items in pool.map(build, range(len(batch)), chunksize=1):
            for lv, meta, vec in items:
                per_level[lv].append((meta, vec))
    test = tiles_of("test")
    results: dict[str, list] = {c["id"]: [] for c in batch}
    truths = {c["id"]: Truth(c, objs) for c in batch}
    cmap = {c["id"]: c for c in batch}
    for lv, items in per_level.items():
        if not items:
            continue
        Q = np.vstack([v for _, v in items])
        ids, sc, st = search_level(lv, test, Q, TOPK[lv])
        for j, (meta, _) in enumerate(items):
            c = cmap[meta["concept"]]
            results[c["id"]].append(meta | evaluate(c, truths[c["id"]], lv, ids[j], sc[j], lays[lv]))
        log("level done", level=lv, queries=len(Q), gmac=st["gmac_per_s_wall"])
    boot_rng = np.random.default_rng(7)
    for c in batch:
        rows = results[c["id"]]
        summ = {}
        for var in sorted({r["variant"] for r in rows}):
            for mt in ("precision@50", "precision@200"):
                vals = np.array([r[mt] for r in rows if r["variant"] == var and r.get(mt) is not None])
                if not len(vals):
                    continue
                bs = vals[boot_rng.integers(len(vals), size=(BOOT, len(vals)))].mean(1)
                summ.setdefault(var, {})[mt] = {"mean": round(float(vals.mean()), 4), "ci95": [round(float(np.percentile(bs, 2.5)), 4),
                                                round(float(np.percentile(bs, 97.5)), 4)], "n": int(len(vals))}
        out = DATA / "results" / "lo" / f"{safe(c['id'])}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"concept": c["id"], "median_area_m2": c["median_area_m2"], "summary": summ, "rows": rows}))
        upload(out, f"results/lo/{out.name}")
    log("done", concepts=len(batch))


if __name__ == "__main__":
    main()
