"""Showdown evaluation: recall@K against M0, and the real-world check against OSM objects.

    python -m bench40m.showdown_eval --tag TAG --osmref DIR --seeds seeds/seeds-v3-demo.json [--data-dir /mnt/data]

Objects (the sparse form of the test 5/6 rules, earthgrep.objects): a method's top-10,000 cells of a query are linked
into one object when they lie within LINK_M = 500 m of each other (test 5/6's close_m) in the same UTM zone, and
objects are ranked by their best cell. An object hits an OSM reference feature (bench40m.osmref) when one of its cell
centres lies in the feature's polygon buffered by BUFFER_M = 100 m (CONUS Albers, EPSG:5070): 40 m cells and OSM
outlines need some slack. Per query:
- precision@50: share of the top 50 objects with a hit of the query's concept;
- OSM recall: distinct reference features hit by the top N_RECALL = 200 objects / all features in CONUS land. 200
  objects is about what the top 10,000 cells hold for an airport query (large sites span hundreds of 40 m cells) and
  a few pages of results for a person; the absolute value is small by design (one region's prototype against
  every site in the country) and compares methods, not concepts;
- hits by region (top 50 objects, by the region box of their best cell; "other" outside the five boxes).
"""

import argparse
import json
from pathlib import Path

import geopandas as gpd
import numpy as np
from pyproj import Transformer
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree
from shapely import STRtree, points

from bench40m import runinfo
from earthgrep.config import Settings
from earthgrep.links import gmaps_link
from earthgrep_index.layerview import LayerView, split_ids

LINK_M = 500.0
BUFFER_M = 100.0
TOP_PRECISION = 50
N_RECALL = 200
TO_ALBERS = Transformer.from_crs(4326, 5070, always_xy=True)


def objects(zone: np.ndarray, x: np.ndarray, y: np.ndarray, scores: np.ndarray, link_m: float) -> list[dict]:
    """Cells -> objects: single linkage within link_m per zone; [{cells: indices, peak: index}] by peak score."""
    n = len(scores)
    rows, cols = [], []
    for z in np.unique(zone):
        idx = np.flatnonzero(zone == z)
        pairs = cKDTree(np.c_[x[idx], y[idx]]).query_pairs(link_m, output_type="ndarray")
        rows.append(idx[pairs[:, 0]])
        cols.append(idx[pairs[:, 1]])
    r = np.concatenate(rows) if rows else np.empty(0, int)
    c = np.concatenate(cols) if cols else np.empty(0, int)
    _, label = connected_components(coo_matrix((np.ones(len(r)), (r, c)), shape=(n, n)), directed=False)
    out = []
    for lab in np.unique(label):
        cells = np.flatnonzero(label == lab)
        out.append({"cells": cells, "peak": int(cells[np.argmax(scores[cells])])})
    out.sort(key=lambda o: -scores[o["peak"]])
    return out


def hits(objs: list[dict], px: np.ndarray, py: np.ndarray, ref: list, buffer_m: float) -> list[set[int]]:
    """Per object, the indices of the reference polygons (projected, metres) within buffer_m of one of its cells."""
    tree = STRtree([g.buffer(buffer_m) for g in ref])
    cell_of, feat = tree.query(points(px, py), predicate="intersects")
    per_cell: dict[int, set[int]] = {}
    for c, f in zip(cell_of.tolist(), feat.tolist(), strict=True):
        per_cell.setdefault(c, set()).add(f)
    return [set().union(*(per_cell.get(int(c), set()) for c in o["cells"])) for o in objs]


def metrics(obj_hits: list[set[int]], n_ref: int, top_precision: int, top_recall: int) -> dict:
    top = obj_hits[:top_precision]
    found = set().union(*obj_hits[:top_recall]) if obj_hits else set()
    return {
        "objects": len(obj_hits),
        "precision": sum(bool(h) for h in top) / len(top) if top else 0.0,
        "osm_recall": len(found) / n_ref,
        "features_found": len(found),
    }


def region_of(lat: float, lon: float, regions: dict) -> str:
    for name, (w, s, e, n) in regions.items():
        if w <= lon <= e and s <= lat <= n:
            return name
    return "other"


def cell_coords(layer: LayerView, ids: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """zone, UTM x/y in the tile's own zone (for linking), lat/lon (for OSM and links) of internal ids."""
    tiles, offs = split_ids(ids)
    zone = np.empty(len(ids), object)
    x, y = np.empty(len(ids)), np.empty(len(ids))
    for t in np.unique(tiles):
        sel = tiles == t
        meta = layer.tiles[int(t)]
        zone[sel] = meta.zone
        x[sel], y[sel] = meta.cell_xy(offs[sel])
    lat, lon = layer.latlon(ids)
    return zone, x, y, lat, lon


def evaluate_list(layer: LayerView, ids: np.ndarray, scores: np.ndarray, ref: list, regions: dict) -> dict:
    """Objects of one ranked cell list, their OSM hits, the metrics, and the top objects for the report."""
    zone, x, y, lat, lon = cell_coords(layer, ids)
    objs = objects(zone, x, y, scores, LINK_M)
    px, py = TO_ALBERS.transform(lon, lat)
    h = hits(objs, np.asarray(px), np.asarray(py), ref, BUFFER_M)
    by_region: dict[str, int] = {}
    tops = []
    for o, hit in zip(objs[:TOP_PRECISION], h[:TOP_PRECISION], strict=False):
        la, lo = float(lat[o["peak"]]), float(lon[o["peak"]])
        if hit:
            reg = region_of(la, lo, regions)
            by_region[reg] = by_region.get(reg, 0) + 1
        tops.append(
            {
                "lat": round(la, 5),
                "lon": round(lo, 5),
                "score": round(float(scores[o["peak"]]), 4),
                "cells": len(o["cells"]),
                "hits": sorted(hit),
                "gmaps": gmaps_link(la, lo),
            }
        )
    found = sorted(set().union(*h[:N_RECALL])) if h else []
    return metrics(h, len(ref), TOP_PRECISION, N_RECALL) | {"hits_by_region": by_region, "top": tops, "found": found}


def recall_at(ids: np.ndarray, ref_ids: np.ndarray, k: int) -> float:
    return len(set(ids[:k].tolist()) & set(ref_ids[:k].tolist())) / min(k, len(ref_ids)) if len(ref_ids) else 0.0


def main() -> None:
    from bench40m.showdown import load_method, method_dir, method_runs

    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--tag", required=True)
    p.add_argument("--osmref", type=Path, required=True)
    p.add_argument("--seeds", type=Path, required=True)
    p.add_argument("--data-dir", type=Path, default=Settings().data_dir)
    p.add_argument("--year", type=int, default=2024)
    p.add_argument("--level", type=int, default=40)
    p.add_argument("--tiles", nargs="+", help="the --tiles of the method runs (smoke)")
    args = p.parse_args()
    from bench40m import layersel

    layer = layersel.open_layer(args.data_dir / "layers" / str(args.year) / f"l{args.level}", None, args.tiles)
    seeds = json.loads(args.seeds.read_text())
    concept_of = {q["query_id"]: q["concept"] for q in seeds["queries"]}
    refs, names = {}, {}
    for concept in sorted(set(concept_of.values())):
        gdf = gpd.read_parquet(args.osmref / f"{concept}.parquet")
        refs[concept] = list(gdf.to_crs("EPSG:5070").geometry)
        names[concept] = [f"{n} ({o})" for n, o in zip(gdf["name"], gdf["osm"], strict=True)]
    params = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    run_id, run_dir = runinfo.start(params, args.data_dir, "showdown-eval")
    methods = {m: load_method(p) for m, p in method_runs(args.data_dir, args.tag).items()}
    if "M0" not in methods:
        raise FileNotFoundError("no M0 result: recall@K needs the exact reference")
    m0 = methods["M0"]["lists"]
    out: dict = {
        "run_id": run_id,
        "tag": args.tag,
        "osm_counts": {c: len(r) for c, r in refs.items()},
        "feature_names": names,
        "methods": {},
    }
    for m, res in methods.items():
        per = {}
        for key, (ids, scores) in res["lists"].items():
            qid, _config, k = key.split("|")
            row = {"recall_vs_M0": recall_at(ids, m0[f"{qid}|exact|{k}"][0], int(k))}
            if int(k) == max(int(x.split("|")[2]) for x in res["lists"]):
                row |= evaluate_list(layer, ids, scores, refs[concept_of[qid]], seeds["regions"])
            per[key] = row
        out["methods"][m] = {"run_id": res["run_id"], "lists": per}
    (run_dir / "showdown-eval.json").write_text(json.dumps(out))
    (method_dir(args.data_dir, args.tag) / "eval.run").write_text(run_id)
    runinfo.finish(run_dir, {})
    print(json.dumps({"run_id": run_id, "methods": sorted(out["methods"])}))


if __name__ == "__main__":
    main()
