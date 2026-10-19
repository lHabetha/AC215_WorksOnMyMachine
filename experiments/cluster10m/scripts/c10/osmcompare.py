"""v2 step: is 10 m better than 40 m in the real world? OSM precision of exact search over the subset area.

    python -m c10.osmcompare --seeds ~/repo/experiments/bench-40m/seeds/seeds-v2-queries.json

Queries: the seeds-v2 queries of the two concepts with an OSM reference (airport, solar_farm), with the seeds valid
at BOTH levels (same seed set, so the levels differ only in resolution). For each level, bench40m.exact over the
subset tiles: 10 m (the l10 layer of step 3) and 40 m (the l40 layer of the same tiles, the 1/4 overview of the same
COGs, restored from the bucket). Hit rule and object rule of the showdown (bench40m.showdown_eval, report
results/showdown-20261015T173607Z): the top cells of a query are linked into objects by single linkage within 500 m
(LINK_M) in each UTM zone, objects are ranked by their best cell, an object hits an OSM feature when one of its cell
centres lies in the feature's polygon buffered by 100 m (EPSG:5070); precision@50 / @200 = share of the top 50 / 200
objects with a hit of the query's concept. Candidate cells: the top 10,000 at 40 m (as in the showdown) and at 10 m
both the top 160,000 (the same ground area, 16 x 10,000) and the top 10,000 (the same count). At 10 m, linkage runs
on the 40 m parent cells of the candidates (each 10 m cell joins its parent's object; positions differ by <= 28 m
against the 500 m rule) because pairwise linkage of 160,000 dense 10 m cells is ~10^9 pairs; hits still use every
10 m cell centre. OSM features are restricted to the subset area (representative point inside a subset tile).
Map data (c) OpenStreetMap contributors, ODbL.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
from pyproj import Transformer
from shapely.geometry import Polygon
from shapely.ops import unary_union

from c10.common import DATA, log, upload, write_json

LAYERS = Path("/mnt/data/layers/2024")
OSM = "gs://earthgrep-dev-layers/osm/showdown-20261015"
CONCEPTS = ("airport", "solar_farm")
VARIANTS = {"40m": (40, 10_000), "10m_same_area": (10, 160_000), "10m_same_count": (10, 10_000)}
TOPS = (50, 200)


def restore_l40(tiles: list[str], zones: list[str]) -> None:
    for ext in ("npy", "json"):  # sidecars last: a .json marks a complete tile (earthgrep.layers)
        urls = [f"gs://earthgrep-dev-layers/layers/2024/l40/{z}/{t}.{ext}" for t, z in zip(tiles, zones, strict=True)]
        for z in sorted(set(zones)):
            (LAYERS / "l40" / z).mkdir(parents=True, exist_ok=True)
            todo = [u for u in urls if f"/l40/{z}/" in u and not (LAYERS / "l40" / z / u.rsplit("/", 1)[1]).exists()]
            if todo:
                subprocess.run(["gcloud", "storage", "cp", "-I", str(LAYERS / "l40" / z)], input="\n".join(todo),
                               text=True, check=True)


def smoke_tiles(seeds_path: Path, tiles: list[str]) -> list[str]:
    """The subset tiles that hold a seed of an airport or solar-farm query (smoke runs)."""
    from earthgrep_index.layerview import LayerView, split_ids

    layer = LayerView(LAYERS / "l10", tiles)
    seeds = json.loads(seeds_path.read_text())
    wanted = {i for q in seeds["queries"] if q["concept"] in CONCEPTS for i in q["seed_ids"]}
    out = set()
    for s in seeds["seeds"]:
        if s["seed_id"] in wanted:
            try:
                t, _ = split_ids(np.array([layer.locate(s["lat"], s["lon"])]))
                out.add(layer.tiles[int(t[0])].tile_id)
            except ValueError:
                continue
    return sorted(out)


def valid_seed(layer, lat: float, lon: float) -> bool:
    from earthgrep_index.layerview import split_ids

    try:
        t, o = split_ids(np.array([layer.locate(lat, lon)]))
    except ValueError:
        return False
    return bool(layer.vectors(int(t[0]))[int(o[0]), 0] != -128)


def area_of(layer) -> Polygon:
    polys = []
    for m in layer.tiles:
        a, _, x0, _, e, y0 = m.transform
        xs, ys = [x0, x0 + a * m.width], [y0, y0 + e * m.height]
        to = Transformer.from_crs(m.epsg, 4326, always_xy=True)
        corners = [to.transform(x, y) for x, y in ((xs[0], ys[0]), (xs[1], ys[0]), (xs[1], ys[1]), (xs[0], ys[1]))]
        polys.append(Polygon(corners))
    return unary_union(polys)


def exact(seeds: Path, level: int, top_n: int, tiles: list[str]) -> Path:
    cmd = [sys.executable, "-m", "bench40m.exact", "--seeds", str(seeds), "--data-dir", "/mnt/data", "--level",
           str(level), "--top-n", str(top_n), "--workers", "64", "--tiles", *tiles]
    r = subprocess.run(cmd, check=True, capture_output=True, text=True)
    last = json.loads([line for line in r.stdout.splitlines() if line.startswith("{")][-1])
    log("exact", level=level, **last)
    return Path("/mnt/data/runs") / last["run_id"] / "exact.npz"


def objects_for(layer, ids: np.ndarray, scores: np.ndarray, level: int) -> tuple[list[dict], np.ndarray, np.ndarray]:
    """Objects (showdown rule) of a ranked cell list, plus every cell's Albers x/y for the hit test."""
    from bench40m.showdown_eval import LINK_M, TO_ALBERS, cell_coords, objects

    zone, x, y, lat, lon = cell_coords(layer, ids)
    px, py = TO_ALBERS.transform(lon, lat)
    if level == 40:
        return objects(zone, x, y, scores, LINK_M), np.asarray(px), np.asarray(py)
    # link the 40 m parents, then hand every 10 m cell its parent's object
    key = np.array([f"{z}/{int(a // 40)}/{int(b // 40)}" for z, a, b in zip(zone, x, y, strict=True)])
    uniq, inv = np.unique(key, return_inverse=True)
    best = np.full(len(uniq), -np.inf)
    np.maximum.at(best, inv, scores)
    pz = np.array([u.split("/")[0] for u in uniq], dtype=object)
    pxx = np.array([int(u.split("/")[1]) * 40 + 20 for u in uniq], float)
    pyy = np.array([int(u.split("/")[2]) * 40 + 20 for u in uniq], float)
    parents = objects(pz, pxx, pyy, best, LINK_M)
    obj_of_parent = np.empty(len(uniq), np.int64)
    for o, ob in enumerate(parents):
        obj_of_parent[ob["cells"]] = o
    members = [[] for _ in parents]
    for cell, par in enumerate(inv):
        members[obj_of_parent[par]].append(cell)
    out = []
    for cells in members:
        mem = np.array(cells)
        out.append({"cells": mem, "peak": int(mem[np.argmax(scores[mem])])})
    out.sort(key=lambda o: -scores[o["peak"]])
    return out, np.asarray(px), np.asarray(py)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--seeds", type=Path, required=True)
    p.add_argument("--smoke", action="store_true", help="only the subset tiles holding the queries' seeds; no upload")
    args = p.parse_args()
    from bench40m.showdown_eval import BUFFER_M, hits
    from earthgrep_index.layerview import LayerView

    plan = json.loads((DATA / "subset.json").read_text())
    restore_l40(plan["tiles"], plan["zones"])
    tiles = plan["tiles"]
    if args.smoke:
        tiles = smoke_tiles(args.seeds, tiles)
    l10 = LayerView(LAYERS / "l10", tiles)
    l40 = LayerView(LAYERS / "l40", tiles)
    if len(l40.tiles) != len(tiles):
        raise RuntimeError("l40 tiles missing")
    osm_dir = DATA / "osmref"
    osm_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["gcloud", "storage", "rsync", "--recursive", OSM, str(osm_dir)], check=True)
    area = area_of(l10)
    refs, names = {}, {}
    for c in CONCEPTS:
        gdf = gpd.read_parquet(osm_dir / f"{c}.parquet")
        gdf = gdf[gdf.geometry.representative_point().within(area)].reset_index(drop=True)
        refs[c] = list(gdf.to_crs("EPSG:5070").geometry)
        names[c] = [f"{n or '(unnamed)'} ({o})" for n, o in zip(gdf["name"], gdf["osm"], strict=True)]
    seeds = json.loads(args.seeds.read_text())
    ok = {s["seed_id"] for s in seeds["seeds"] if valid_seed(l10, s["lat"], s["lon"]) and valid_seed(l40, s["lat"], s["lon"])}
    queries = []
    for q in seeds["queries"]:
        ids = [i for i in q["seed_ids"] if i in ok]
        if q["concept"] in CONCEPTS and ids:
            queries.append(q | {"seed_ids": ids})
    sfile = DATA / "seeds-osm.json"
    write_json(sfile, seeds | {"seeds": [s for s in seeds["seeds"] if s["seed_id"] in ok], "queries": queries})
    log("queries", n=len(queries), refs={c: len(r) for c, r in refs.items()})
    ex = {40: np.load(exact(sfile, 40, 10_000, tiles)), 10: np.load(exact(sfile, 10, 160_000, tiles))}
    layers = {40: l40, 10: l10}
    concept_of = {q["query_id"]: q["concept"] for q in queries}
    per_query: dict = {}
    for name, (level, n_cells) in VARIANTS.items():
        z = ex[level]
        for j, qid in enumerate(str(x) for x in z["query_ids"]):
            ids, sc = z["ids"][j][:n_cells], z["scores"][j][:n_cells]
            keep = ids >= 0
            objs, px, py = objects_for(layers[level], ids[keep], sc[keep], level)
            h = hits(objs, px, py, refs[concept_of[qid]], BUFFER_M)
            row = {"objects": len(objs), "found_top200": sorted(set().union(*h[:200])) if h else []}
            for t in TOPS:
                top = h[:t]
                row[f"precision@{t}"] = round(sum(bool(x) for x in top) / len(top), 4) if top else 0.0
            per_query.setdefault(qid, {"concept": concept_of[qid]})[name] = row
    summary, diffs = {}, {}
    for name in VARIANTS:
        for t in TOPS:
            vals = [per_query[q][name][f"precision@{t}"] for q in per_query]
            summary.setdefault(name, {})[f"precision@{t}"] = {"mean": round(float(np.mean(vals)), 4),
                                                              "median": round(float(np.median(vals)), 4)}
    for q, row in per_query.items():
        nm = names[row["concept"]]
        a, b = set(row["10m_same_area"]["found_top200"]), set(row["40m"]["found_top200"])
        diffs[q] = {"10m_only": [nm[i] for i in sorted(a - b)][:40], "40m_only": [nm[i] for i in sorted(b - a)][:40],
                    "both": len(a & b)}
    res = {"queries": len(per_query), "osm_features_in_area": {c: len(r) for c, r in refs.items()},
           "variants": {k: {"level_m": v[0], "top_cells": v[1]} for k, v in VARIANTS.items()},
           "summary": summary, "per_query": per_query, "found_differences_top200_objects": diffs,
           "exact_runs": {lv: str(z["fingerprint"]) for lv, z in ex.items()}}
    out = DATA / ("osm-smoke" if args.smoke else "osm") / "osm-compare.json"
    write_json(out, res)
    if not args.smoke:
        upload(out, "osm/osm-compare.json")
        upload(sfile, "osm/seeds-osm.json")
    log("done", summary=summary)


if __name__ == "__main__":
    main()
