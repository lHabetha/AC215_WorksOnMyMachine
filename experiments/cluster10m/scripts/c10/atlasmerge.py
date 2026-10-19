"""Atlas P1: the concept list (OSM + CDL + NLCD + USWTDB + EIA-860) and one object table for the object concepts.

    python -m c10.atlasmerge

Raster classes become landcover concepts when their samples (c10.atlasext) number >= MIN_RASTER_TRAIN in TRAIN
tiles and >= MIN_RASTER_TEST in TEST tiles. CDL: crop classes only (its non-crop classes repeat NLCD). Point sources
(USWTDB turbines, EIA plants by technology) become point-dominated object concepts when they have >= 30 train and
>= 15 test points; their evaluation buffer: turbines 40 m (tower, pad, access), EIA solar sqrt(MW * 2.5 ha / pi),
other EIA plants 300 m (plant coordinates are approximate). Concepts are ordered round-robin across sources and
types, so any prefix of the list (a partial atlas) is balanced. Outputs DATA/labels/concepts.json, objects.parquet.
"""

import hashlib
import json

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import Point

from c10.common import DATA, log, upload, write_json

D = DATA / "labels"
MIN_RASTER_TRAIN, MIN_RASTER_TEST = 2000, 500
NLCD = {11: "open water", 12: "perennial ice/snow", 21: "developed, open space", 22: "developed, low intensity",
        23: "developed, medium intensity", 24: "developed, high intensity", 31: "barren land", 41: "deciduous forest",
        42: "evergreen forest", 43: "mixed forest", 52: "shrub/scrub", 71: "grassland/herbaceous", 81: "pasture/hay",
        82: "cultivated crops", 90: "woody wetlands", 95: "emergent herbaceous wetlands"}
CDL = {1: "corn", 2: "cotton", 3: "rice", 4: "sorghum", 5: "soybeans", 6: "sunflower", 10: "peanuts", 12: "sweet corn",
       21: "barley", 22: "durum wheat", 23: "spring wheat", 24: "winter wheat", 26: "double crop winter wheat/soybeans",
       27: "rye", 28: "oats", 29: "millet", 31: "canola", 36: "alfalfa", 37: "other hay/non alfalfa", 41: "sugarbeets",
       42: "dry beans", 43: "potatoes", 44: "other crops", 45: "sugarcane", 46: "sweet potatoes", 47: "misc vegs & fruits",
       48: "watermelons", 49: "onions", 53: "peas", 54: "tomatoes", 57: "herbs", 58: "clover/wildflowers",
       59: "sod/grass seed", 61: "fallow/idle cropland", 66: "cherries", 67: "peaches", 68: "apples", 69: "grapes",
       70: "christmas trees", 71: "other tree crops", 72: "citrus", 74: "pecans", 75: "almonds", 76: "walnuts",
       77: "pears", 92: "aquaculture", 204: "pistachios", 205: "triticale", 206: "carrots", 208: "garlic",
       209: "cantaloupes", 211: "olives", 212: "oranges", 213: "honeydew melons", 214: "broccoli", 216: "peppers",
       217: "pomegranates", 218: "nectarines", 219: "greens", 220: "plums", 221: "strawberries", 222: "squash",
       225: "double crop winter wheat/corn", 226: "double crop oats/corn", 227: "lettuce", 228: "double crop triticale/corn",
       229: "pumpkins", 236: "double crop winter wheat/sorghum", 237: "double crop barley/corn",
       238: "double crop winter wheat/cotton", 240: "double crop soybeans/oats", 241: "double crop corn/soybeans",
       242: "blueberries", 243: "cabbage", 250: "cranberries", 254: "double crop barley/soybeans"}


def fold_of(cid: str) -> int:
    return int(hashlib.sha256(cid.encode()).hexdigest(), 16) % 5


def main() -> None:
    tiles = json.loads((D / "splits.json").read_text())["tiles"]
    split_of = np.array([t["split"] for t in tiles])
    osm = json.loads((D / "concepts-osm.json").read_text())
    concepts = {"osm": osm["concepts"]}
    dropped = dict(osm["dropped"])
    sources = {"osm": "OpenStreetMap, Geofabrik US extract 2026-10-14"}
    for src, names in (("nlcd", NLCD), ("cdl", CDL)):
        st = json.loads((D / f"ext-{src}.json").read_text()) if (D / f"ext-{src}.json").exists() else {"ok": False}
        if not st.get("ok"):
            dropped[f"{src}:*"] = f"source unavailable: {st.get('error')}"
            continue
        sources[src] = st["url"]
        s = pd.read_parquet(D / f"rsamples-{src}.parquet")
        s["split"] = split_of[s["tile"].to_numpy()]
        out = []
        for code, g in s.groupby("cls"):
            if int(code) not in names:
                continue
            n = {k: int((g["split"] == k).sum()) for k in ("train", "val", "test")}
            cid = f"{src}:{int(code)}"
            if n["train"] < MIN_RASTER_TRAIN or n["test"] < MIN_RASTER_TEST:
                dropped[cid] = f"too few samples {n}"
                continue
            out.append({"id": cid, "source": src, "name": names[int(code)], "code": int(code), "type": "landcover",
                        "n": n, "point_dominated": False, "median_area_m2": None, "radius_m": None, "fold": fold_of(cid)})
        concepts[src] = out
    objs = [gpd.read_parquet(D / "objects-osm.parquet")]
    for src in ("uswtdb", "eia"):
        st = json.loads((D / f"ext-{src}.json").read_text()) if (D / f"ext-{src}.json").exists() else {"ok": False}
        if not st.get("ok"):
            dropped[f"{src}:*"] = f"source unavailable: {st.get('error')}"
            continue
        sources[src] = st["url"]
        df = pd.read_parquet(D / f"objects-{src}.parquet")
        out = []
        for cid, g in df.groupby("concept"):
            n = {k: int((g["split"] == k).sum()) for k in ("train", "val", "test")}
            if n["train"] < 30 or n["test"] < 15:
                dropped[cid] = f"too few objects {n}"
                continue
            if cid.endswith("solar_pv"):
                buf = float(np.clip(np.median(np.sqrt(g["capacity_mw"].fillna(1) * 2.5e4 / np.pi)), 30, 1500))
            elif cid.startswith("uswtdb"):
                buf = 40.0
            else:
                buf = 300.0
            out.append({"id": cid, "source": src, "name": cid.split(":", 1)[1].replace("_", " "), "type": "object",
                        "n": n, "point_share": 1.0, "point_dominated": True, "median_area_m2": None,
                        "radius_m": max(50.0, buf), "point_buffer_m": buf, "fold": fold_of(cid)})
            gg = g.copy()
            gg["osm"] = ""
            gg["tags"] = ""
            gg["feature"] = -1
            gg["geometry"] = [Point(x, y) for x, y in zip(gg["lon"], gg["lat"], strict=True)]
            objs.append(gpd.GeoDataFrame(gg, geometry="geometry", crs="EPSG:4326"))
        concepts[src] = out
    # round-robin across (source, type) groups, each group in descending object count
    groups = {}
    for src, cs in concepts.items():
        for c in cs:
            groups.setdefault((src, c["type"]), []).append(c)
    for g in groups.values():
        g.sort(key=lambda c: -sum(c["n"].values()))
    order = []
    while any(groups.values()):
        for k in sorted(groups):
            if groups[k]:
                order.append(groups[k].pop(0))
    allobj = pd.concat(objs, ignore_index=True)
    allobj = gpd.GeoDataFrame(allobj, geometry="geometry", crs="EPSG:4326")
    allobj.to_parquet(D / "objects.parquet")
    write_json(D / "concepts.json", {"concepts": order, "dropped": dropped, "sources": sources})
    for f in ("objects.parquet", "concepts.json"):
        upload(D / f, f"labels/{f}")
    log("done", concepts=len(order), by_source={s: len(c) for s, c in concepts.items()}, dropped=len(dropped))


if __name__ == "__main__":
    main()
