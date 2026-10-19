"""Study step: classes, train/test split by tile, seeds and query vectors at 10, 20 and 40 m.

    python -m c10.studyseeds

- Objects: study-osm classes.parquet restricted to objects whose representative point lies in a subset tile
  (tile = the l40 cell's tile; the same tile numbering at every level). Classes with < MIN_OBJECTS are dropped.
- Size of a class: median area of its polygon objects (point features are 10 m circles); radius: st.site_radius.
- Split: the 178 tiles permuted with seed SPLIT_SEED, first half TRAIN, second half TEST (fixed).
- Seeds: SEEDS_PER_CLASS objects per class, drawn with a fixed random seed among its polygon objects (all objects
  for a class with fewer than 5 polygons), keeping only objects whose cell under the representative point is valid at
  10, 20 and 40 m. The plan says "centroid"; the representative point is used because a centroid can fall outside
  a concave polygon (e.g. an L-shaped plant). 20/40 m seed = the cell containing that point.
- Queries per class and level: single (each seed's cell vector), mean5 (normalised mean of the 5), concept
  (normalised mean of per-object mean vectors over the class's objects in the TRAIN tiles: per object the cells under
  its representative point and up to POINTS_PER_OBJECT random points inside it; at most MAX_CONCEPT_OBJECTS objects).
Outputs (DATA/seeds): queries.json, q-l{10,20,40}.npy (unit float32), and DATA/osm/objects.parquet, groups.json.
"""


import os

import geopandas as gpd
import numpy as np
import shapely

from c10.common import DATA, log, upload, write_json
from c10.st import LEVELS, layer, locate_many, site_radius

MIN_OBJECTS = int(os.environ.get("C10_MIN_OBJECTS", "30"))  # lower only in smoke runs
SEEDS_PER_CLASS = 5
SPLIT_SEED = 42
POINTS_PER_OBJECT = 15
MAX_CONCEPT_OBJECTS = 2000
MASKED = -128


def unit_vec(lay, ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(unit float64 vectors of the valid cells, mask of valid) for internal ids (-1 = outside)."""
    ok = ids >= 0
    vec = np.zeros((len(ids), 64))
    if ok.any():
        raw = lay.gather(ids[ok])
        good = raw[:, 0] != MASKED
        f = raw.astype(np.float64)
        f = (f / 127.5) ** 2 * np.sign(f)
        f /= np.maximum(np.linalg.norm(f, axis=1, keepdims=True), 1e-12)
        sub = np.flatnonzero(ok)
        vec[sub[good]] = f[good]
        ok[sub[~good]] = False
    return vec, ok


def points_inside(geom, n: int, rng: np.random.Generator) -> np.ndarray:
    minx, miny, maxx, maxy = geom.bounds
    xs = rng.uniform(minx, maxx, 8 * n)
    ys = rng.uniform(miny, maxy, 8 * n)
    inside = shapely.contains_xy(geom, xs, ys)
    return np.c_[xs[inside], ys[inside]][:n]


def main() -> None:
    from earthgrep_index.layerview import split_ids

    out = DATA / "seeds"
    out.mkdir(parents=True, exist_ok=True)
    lays = {lv: layer(lv) for lv in LEVELS}
    objs = gpd.read_parquet(DATA / "osm" / "classes.parquet")
    rep = objs.geometry.representative_point()
    lat, lon = rep.y.to_numpy(), rep.x.to_numpy()
    ids40 = locate_many(lays[40], lat, lon)
    objs["tile"] = np.where(ids40 >= 0, split_ids(np.maximum(ids40, 0))[0], -1)
    objs["lat"], objs["lon"] = lat, lon
    objs = objs[objs["tile"] >= 0].reset_index(drop=True)
    n_tiles = len(lays[40].tiles)
    train = np.zeros(n_tiles, bool)
    train[np.random.default_rng(SPLIT_SEED).permutation(n_tiles)[: n_tiles // 2]] = True
    objs["test"] = ~train[objs["tile"].to_numpy()]
    groups, dropped = {}, {}
    for cls, g in objs.groupby("cls"):
        if len(g) < MIN_OBJECTS:
            dropped[cls] = len(g)
            continue
        poly = g[~g["from_point"]]
        med = float(poly.to_crs("EPSG:5070").area.median()) if len(poly) else None
        groups[cls] = {"objects": len(g), "polygons": len(poly), "median_polygon_area_m2": med,
                       "radius_m": site_radius(med) if med is not None else 50.0,
                       "train_objects": int((~g["test"]).sum()), "test_objects": int(g["test"].sum())}
    objs = objs[objs["cls"].isin(groups)].reset_index(drop=True)
    (DATA / "osm").mkdir(parents=True, exist_ok=True)
    objs.to_parquet(DATA / "osm" / "objects.parquet")
    alb = objs.to_crs("EPSG:5070")
    queries: list[dict] = []
    vecs: dict[int, list] = {lv: [] for lv in LEVELS}
    for gi, (cls, info) in enumerate(sorted(groups.items())):
        rows = np.flatnonzero(objs["cls"].to_numpy() == cls)
        polyrows = rows[~objs["from_point"].to_numpy()[rows]]
        cand = polyrows if len(polyrows) >= SEEDS_PER_CLASS else rows
        rng = np.random.default_rng(1000 + gi)
        seeds, seed_vec = [], {lv: [] for lv in LEVELS}
        for r in rng.permutation(cand):
            ids = {lv: locate_many(lays[lv], objs["lat"].to_numpy()[[r]], objs["lon"].to_numpy()[[r]]) for lv in LEVELS}
            got = {lv: unit_vec(lays[lv], ids[lv]) for lv in LEVELS}
            if all(got[lv][1][0] for lv in LEVELS):
                seeds.append(int(r))
                for lv in LEVELS:
                    seed_vec[lv].append(got[lv][0][0])
            if len(seeds) == SEEDS_PER_CLASS:
                break
        info["seeds"] = [{"row": s, "osm": objs["osm"].iloc[s], "name": objs["name"].iloc[s],
                          "lat": round(float(objs["lat"].iloc[s]), 6), "lon": round(float(objs["lon"].iloc[s]), 6)}
                         for s in seeds]
        for i, s in enumerate(seeds):
            queries.append({"qid": f"{cls}|single|{i}", "cls": cls, "kind": "single", "exclude": [s]})
            for lv in LEVELS:
                vecs[lv].append(seed_vec[lv][i])
        queries.append({"qid": f"{cls}|mean5", "cls": cls, "kind": "mean5", "exclude": seeds})
        for lv in LEVELS:
            m = np.mean(seed_vec[lv], axis=0)
            vecs[lv].append(m / np.linalg.norm(m))
        # concept vector from the TRAIN tiles
        tr = rows[~objs["test"].to_numpy()[rows]]
        tr = rng.permutation(tr)[:MAX_CONCEPT_OBJECTS]
        pts_alb, owner = [], []
        for j, r in enumerate(tr):
            geom = alb.geometry.iloc[r]
            p = alb.geometry.iloc[r].representative_point()
            pts = [[p.x, p.y]]
            if not objs["from_point"].iloc[r]:
                pts += points_inside(geom, POINTS_PER_OBJECT, rng).tolist()
            pts_alb += pts
            owner += [j] * len(pts)
        pts_alb, owner = np.array(pts_alb), np.array(owner)
        from pyproj import Transformer

        plon, plat = Transformer.from_crs(5070, 4326, always_xy=True).transform(pts_alb[:, 0], pts_alb[:, 1])
        used = {}
        for lv in LEVELS:
            v, ok = unit_vec(lays[lv], locate_many(lays[lv], np.asarray(plat), np.asarray(plon)))
            sums = np.zeros((len(tr), 64))
            cnt = np.zeros(len(tr))
            np.add.at(sums, owner[ok], v[ok])
            np.add.at(cnt, owner[ok], 1)
            means = sums[cnt > 0] / cnt[cnt > 0, None]
            means /= np.linalg.norm(means, axis=1, keepdims=True)
            c = means.mean(axis=0)
            vecs[lv].append(c / np.linalg.norm(c))
            used[str(lv)] = int((cnt > 0).sum())
        info["concept_objects_used"] = used
        queries.append({"qid": f"{cls}|concept", "cls": cls, "kind": "concept", "exclude": []})
        log("class", cls=cls, seeds=len(seeds), concept_objects=used)
    for lv in LEVELS:
        np.save(out / f"q-l{lv}.npy", np.asarray(vecs[lv], np.float32))
    write_json(out / "queries.json", {"queries": queries, "train_tiles": np.flatnonzero(train).tolist(),
                                      "split_seed": SPLIT_SEED})
    write_json(out / "groups.json", {"groups": groups, "dropped": dropped})
    upload(out, "seeds")
    upload(DATA / "osm" / "objects.parquet", "osm/objects.parquet")
    log("done", classes=len(groups), queries=len(queries))


if __name__ == "__main__":
    main()
