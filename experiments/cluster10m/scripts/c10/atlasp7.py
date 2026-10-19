"""Atlas P7: change detection 2018 -> 2024 at 10 m on the subset.

    python -m c10.atlasp7

For every subset tile, the 2018 tile with the same UTM zone and bounds (AEF index; tile names differ by year) is read
at 10 m from Google's bucket and compared cell by cell with the 2024 tile on the SSD (cells valid in both years):
- change = 1 - cos(v2018, v2024);
- targeted "2018 ~ cropland / grassland AND 2024 ~ solar" = min(max(v2018 . w_crop, v2018 . w_grass), v2024 . w_solar)
  with the 10 m M5 probes of NLCD cultivated crops (82), NLCD grassland / pasture (71, 81) and OSM plant:source=solar
  (applied to 2018 too: the AEF space is the same every year).
The top KEEP cells per tile per score are kept, merged into the global top TOP cells, turned into sites (radius
RADIUS_M) and checked against the EIA-860M solar PV and wind plants with operating year 2019-2024 inside the subset
(points buffered as their concepts): precision@50 / @200 over sites, and the share of those new plants hit by the top
200 / 1,000 sites. All subset tiles are used (nothing is trained here).
Output DATA/results/p7/change.json.
"""

import json
import time
from multiprocessing import get_context
from pathlib import Path

import geopandas as gpd
import numpy as np
import shapely

from c10.atlascore import concepts, safe, unit
from c10.common import CACHE, DATA, log, upload

KEEP = 50_000
TOP = 400_000
RADIUS_M = 300.0
WORKERS = 16
G: dict = {}


def m5(cid: str) -> np.ndarray | None:
    r = DATA / "results" / "p2" / "l10" / f"{safe(cid)}.json"
    qm = r.with_suffix(".qmeta.json")
    if not qm.exists():
        return None
    meta = json.loads(qm.read_text())
    i = next((i for i, m in enumerate(meta) if m["method"] == "M5"), None)
    return None if i is None else np.load(r.with_suffix(".queries.npy"))[i].astype(np.float32)


def urls_2018(lay) -> list[str | None]:
    from earthgrep.aef import load_index, tile_url

    idx = load_index(CACHE, "gcs")
    y24, y18 = idx[idx.year == 2024], idx[idx.year == 2018]
    out = []
    for m in lay.tiles:
        r = y24[y24.path.map(lambda p, t=m.tile_id: Path(p).stem == t)]
        if not len(r):
            out.append(None)
            continue
        r = r.iloc[0]
        hit = y18[(y18.utm_zone == r.utm_zone) & ((y18.utm_west - r.utm_west).abs() < 1) & ((y18.utm_south - r.utm_south).abs() < 1)]
        out.append(tile_url(hit.iloc[0].path) if len(hit) else None)
    return out


def one(t: int) -> dict:
    from earthgrep.aef import read_level

    lay, url = G["lay"], G["urls"][t]
    if url is None:
        return {"t": t, "ok": False}
    raw = read_level(url, 10).data
    v18 = np.moveaxis(raw, 0, -1).reshape(-1, 64)
    v24 = lay.vectors(t)
    if len(v18) != len(v24):
        return {"t": t, "ok": False, "why": "shape"}
    keep = {"change": ([], []), "target": ([], [])}
    for s in range(0, len(v24), 1 << 22):
        a = v18[s : s + (1 << 22)]
        b = np.asarray(v24[s : s + (1 << 22)])
        ok = np.flatnonzero((a[:, 0] != -128) & (b[:, 0] != -128))
        if not len(ok):
            continue
        ua, ub = unit(a[ok]).astype(np.float32), unit(b[ok]).astype(np.float32)
        ch = 1 - (ua * ub).sum(1)
        tg = np.minimum(np.maximum(ua @ G["w_crop"], ua @ G["w_grass"]), ub @ G["w_solar"])
        ids = (np.int64(t) << 32) | (ok + s)
        for name, sc in (("change", ch), ("target", tg)):
            top = np.argpartition(-sc, min(KEEP, len(sc) - 1))[:KEEP] if len(sc) > KEEP else np.arange(len(sc))
            keep[name][0].append(ids[top])
            keep[name][1].append(sc[top].astype(np.float32))
    out = {"t": t, "ok": True}
    for name, (i, s) in keep.items():
        if i:
            i, s = np.concatenate(i), np.concatenate(s)
            top = np.argpartition(-s, min(KEEP, len(s) - 1))[:KEEP] if len(s) > KEEP else np.arange(len(s))
            out[name] = (i[top], s[top])
    return out


def main() -> None:
    from c10.st import cell_xy, layer, sites

    lay = layer(10)
    cs = {c["id"]: c for c in concepts()}
    w = {"w_crop": m5("nlcd:82"), "w_grass": m5("nlcd:71") if m5("nlcd:71") is not None else m5("nlcd:81"),
         "w_solar": m5("osm:plant:source=solar") if m5("osm:plant:source=solar") is not None else m5("osm:generator:source=solar")}
    if any(v is None for v in w.values()):
        raise FileNotFoundError(f"missing 10 m M5 probes: {[k for k, v in w.items() if v is None]}")
    G.update(lay=lay, urls=urls_2018(lay), **w)
    t0 = time.time()
    with get_context("fork").Pool(WORKERS) as pool:
        parts = pool.map(one, range(len(lay.tiles)), chunksize=1)
    read_s = time.time() - t0
    objs = gpd.read_parquet(DATA / "labels" / "objects.parquet")
    new = objs[objs["concept"].isin(["eia:solar_pv", "eia:wind"]) & objs["op_year"].between(2019, 2024)].to_crs("EPSG:5070")
    bufs = np.array([cs[c]["point_buffer_m"] if c in cs else 300.0 for c in new["concept"]])
    geoms = shapely.buffer(new.geometry.to_numpy(), bufs)
    tree = shapely.STRtree(geoms)
    res = {"tiles": len(parts), "tiles_ok": sum(p["ok"] for p in parts), "read_s": round(read_s, 1),
           "new_plants": {c: int((new["concept"] == c).sum()) for c in ("eia:solar_pv", "eia:wind")}, "scores": {}}
    for name in ("change", "target"):
        ids = np.concatenate([p[name][0] for p in parts if p["ok"] and name in p])
        sc = np.concatenate([p[name][1] for p in parts if p["ok"] and name in p])
        o = np.argsort(-sc, kind="stable")[:TOP]
        ids, sc = ids[o], sc[o]
        zone, x, y, ax, ay = cell_xy(lay, ids)
        cell, obj = tree.query(shapely.box(ax - 5, ay - 5, ax + 5, ay + 5), predicate="intersects")
        per = {}
        for ci, oi in zip(cell.tolist(), obj.tolist(), strict=True):
            per.setdefault(ci, set()).add(oi)
        ranked = [set().union(*(per.get(int(i), set()) for i in s)) for s in sites(zone, x, y, sc, RADIUS_M, 10)]
        hit = np.array([bool(r) for r in ranked])
        row = {"sites": len(ranked)}
        for t in (50, 200):
            row[f"precision@{t}"] = round(float(hit[:t].mean()), 4) if len(hit) else None
        for t in (200, 1000):
            found = set().union(*ranked[:t]) if ranked else set()
            row[f"new_plant_recall@{t}"] = round(len(found) / max(1, len(new)), 4)
        res["scores"][name] = row
    out = DATA / "results" / "p7" / "change.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1))
    upload(out, "results/p7/change.json")
    log("p7 done", **{k: v for k, v in res.items() if k != "scores"}, scores=res["scores"])


if __name__ == "__main__":
    main()
