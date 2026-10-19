"""Atlas P1: positive cells of every concept at 10, 20, 40, 80 and 160 m, and background samples.

    python -m c10.atlaspos --part I --parts N      # positives of every N-th concept starting at I
    python -m c10.atlaspos --background            # background samples per level

Positives (DATA/labels/pos/<concept>.parquet; one row per sample point, the cell under it at every level):
- object / OSM-landcover concepts: at most MAX_OBJ objects per split (random, fixed seed); per polygon its
  representative point (rep = True, the seed cell) plus up to EXTRA_MAX random points inside, about one per
  POINT_AREA_M2; per point feature its point (kind = "point"; POINT RULE: training uses polygons, points only for
  point-dominated concepts, flagged in the concept list);
- raster landcover concepts: the 40 m grid samples of the class (c10.atlasext), at most MAX_RASTER per split.
Ids are internal cell ids (subset tile number << 32 | row-major offset) per level; -1 outside the subset.
Background (DATA/labels/bg-l{L}-{split}.npz: vec int8, ids, ax, ay = EPSG:5070 cell centre): BG_N[L] random valid
cells of the TRAIN tiles and BG_VAL_N each of the VAL and TEST tiles (probe tuning; landcover AP samples), uniform
over valid cells.
"""

import argparse
import hashlib
import json
from multiprocessing import get_context

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from pyproj import Transformer

from c10.common import DATA, log, upload

D = DATA / "labels"
LEVELS = (10, 20, 40, 80, 160)
MAX_OBJ = 3000
EXTRA_MAX = 15
POINT_AREA_M2 = 1600.0
MAX_RASTER = 20000
BG_N = {10: 10_000_000, 20: 5_000_000, 40: 5_000_000, 80: 3_000_000, 160: 1_000_000}
BG_VAL_N = 1_000_000
G: dict = {}


def safe(cid: str) -> str:
    return cid.replace(":", "__").replace("=", "_").replace("/", "_").replace(" ", "_")


def _init() -> None:
    from c10.st import layer

    G["lays"] = {lv: layer(lv) for lv in LEVELS}
    G["objs"] = gpd.read_parquet(D / "objects.parquet")
    G["alb"] = G["objs"].to_crs("EPSG:5070")
    G["concepts"] = json.loads((D / "concepts.json").read_text())["concepts"]


def ids_at(lat: np.ndarray, lon: np.ndarray) -> dict:
    from c10.st import locate_many

    return {f"id{lv}": locate_many(G["lays"][lv], lat, lon) for lv in LEVELS}


def object_positives(c: dict, rng: np.random.Generator) -> pd.DataFrame:
    objs = G["objs"]
    rows = np.flatnonzero(objs["concept"].to_numpy() == c["id"])
    keep = []
    for s in ("train", "val", "test"):
        r = rows[objs["split"].to_numpy()[rows] == s]
        keep.append(rng.permutation(r)[:MAX_OBJ])
    rows = np.concatenate(keep)
    to_wgs = Transformer.from_crs(5070, 4326, always_xy=True)
    pts, own, rep, kind = [], [], [], []
    for r in rows:
        g = G["alb"].geometry.iloc[r]
        if objs["from_point"].iloc[r]:
            pts.append((g.x, g.y)), own.append(r), rep.append(True), kind.append("point")
            continue
        p = g.representative_point()
        pts.append((p.x, p.y)), own.append(r), rep.append(True), kind.append("poly")
        n = int(np.clip(objs["area_m2"].iloc[r] / POINT_AREA_M2, 0, EXTRA_MAX))
        if n:
            minx, miny, maxx, maxy = g.bounds
            xs, ys = rng.uniform(minx, maxx, 6 * n), rng.uniform(miny, maxy, 6 * n)
            inside = shapely.contains_xy(g, xs, ys)
            for x, y in list(zip(xs[inside], ys[inside], strict=True))[:n]:
                pts.append((x, y)), own.append(r), rep.append(False), kind.append("poly")
    pts = np.array(pts)
    lon, lat = to_wgs.transform(pts[:, 0], pts[:, 1])
    lat, lon = np.asarray(lat), np.asarray(lon)
    df = pd.DataFrame({"obj": own, "split": objs["split"].to_numpy()[own], "kind": kind, "rep": rep, "lat": lat,
                       "lon": lon, "ax": pts[:, 0], "ay": pts[:, 1]})
    return pd.concat([df, pd.DataFrame(ids_at(lat, lon))], axis=1)


def raster_positives(c: dict, rng: np.random.Generator) -> pd.DataFrame:
    src = c["source"]
    if src not in G:
        s = pd.read_parquet(D / f"rsamples-{src}.parquet")
        tiles = json.loads((D / "splits.json").read_text())["tiles"]
        s["split"] = np.array([t["split"] for t in tiles])[s["tile"].to_numpy()]
        G[src] = s
    s = G[src]
    g = s[s["cls"] == c["code"]]
    parts = [g[g["split"] == k].sample(n=min(MAX_RASTER, int((g["split"] == k).sum())), random_state=int(rng.integers(1 << 30)))
             for k in ("train", "val", "test")]
    g = pd.concat(parts, ignore_index=True)
    lat, lon = g["lat"].to_numpy(), g["lon"].to_numpy()
    ax, ay = Transformer.from_crs(4326, 5070, always_xy=True).transform(lon, lat)
    df = pd.DataFrame({"obj": -1, "split": g["split"].to_numpy(), "kind": "raster", "rep": False, "lat": lat, "lon": lon,
                       "ax": ax, "ay": ay})
    return pd.concat([df, pd.DataFrame(ids_at(lat, lon))], axis=1)


def one(ci: int) -> dict:
    c = G["concepts"][ci]
    out = D / "pos" / f"{safe(c['id'])}.parquet"
    if out.exists():
        return {"id": c["id"], "rows": -1}
    rng = np.random.default_rng(int(hashlib.sha256(c["id"].encode()).hexdigest()[:8], 16))
    df = raster_positives(c, rng) if c["source"] in ("cdl", "nlcd") else object_positives(c, rng)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out)
    upload(out, f"labels/pos/{out.name}")
    return {"id": c["id"], "rows": len(df)}


def background() -> None:
    from c10.fastexact import resident_dir
    from c10.st import cell_xy, layer

    tiles = json.loads((D / "splits.json").read_text())["tiles"]
    split = np.array([t["split"] for t in tiles])
    rng = np.random.default_rng(7)
    for lv in LEVELS:
        lay = layer(lv)
        for s, n in (("train", BG_N[lv]), ("val", BG_VAL_N), ("test", BG_VAL_N)):
            out = D / f"bg-l{lv}-{s}.npz"
            if out.exists():
                continue
            tsel = np.flatnonzero(split == s)
            if lv != 10:
                meta = json.loads((resident_dir(lv) / "tiles.json").read_text())
                vec = np.load(resident_dir(lv) / "vectors.npy", mmap_mode="r")
                ids_all = np.load(resident_dir(lv) / "ids.npy", mmap_mode="r")
                st = np.array(meta["starts"])
                sizes = st[tsel + 1] - st[tsel]
                pick = np.sort(np.concatenate([st[t] + rng.choice(sz, size=min(sz, int(round(n * sz / sizes.sum()))),
                                                                  replace=False) for t, sz in zip(tsel, sizes, strict=True) if sz]))
                v, ids = np.asarray(vec[pick]), np.asarray(ids_all[pick])
            else:
                vs, idl = [], []
                tot = sum(lay.tiles[t].valid_cells for t in tsel)
                for t in tsel:
                    m = lay.tiles[t]
                    want = int(round(n * m.valid_cells / tot))
                    if not want:
                        continue
                    offs = np.unique(rng.integers(m.n_cells, size=int(want * m.n_cells / max(1, m.valid_cells) * 1.3) + 100))
                    rows = np.asarray(lay.vectors(t)[offs])
                    ok = rows[:, 0] != -128
                    sel = rng.permutation(np.flatnonzero(ok))[:want]
                    sel.sort()
                    vs.append(rows[sel])
                    idl.append((np.int64(t) << 32) | offs[sel])
                v, ids = np.concatenate(vs), np.concatenate(idl)
            _, _, _, ax, ay = cell_xy(lay, ids)
            np.savez(out, vec=v, ids=ids, ax=ax.astype(np.float32), ay=ay.astype(np.float32))
            upload(out, f"labels/{out.name}")
            log("background", level=lv, split=s, cells=len(ids))


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--part", type=int, default=0)
    p.add_argument("--parts", type=int, default=1)
    p.add_argument("--background", action="store_true")
    args = p.parse_args()
    if args.background:
        background()
        return
    _init()
    todo = list(range(args.part, len(G["concepts"]), args.parts))
    with get_context("fork").Pool(24) as pool:
        res = pool.map(one, todo, chunksize=1)
    log("done", concepts=len(res), rows=sum(r["rows"] for r in res if r["rows"] > 0))


if __name__ == "__main__":
    main()
