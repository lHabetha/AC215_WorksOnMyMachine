"""Parcels, assessor records and building outlines of the 15 Cape Cod towns -> parquet (EPSG:6348, NAD83(2011) UTM 19N,
the grid of the 2023 and 2025 photos). Source: MassGIS Level 3 parcels (one shapefile zip per town) and MassGIS
structures. Only the columns in KEEP are ever read: owner names, owner addresses and deed references stay in the zips.

    python build_parcels.py <dir with the unpacked L3_SHP_* folders> <structures .gdb> <output dir>
"""

import glob
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio

KEEP = ["PROP_ID", "LOC_ID", "BLDG_VAL", "LAND_VAL", "OTHER_VAL", "TOTAL_VAL", "FY", "LOT_SIZE", "USE_CODE",
        "SITE_ADDR", "ADDR_NUM", "FULL_STR", "LOCATION", "CITY", "ZIP", "YEAR_BUILT", "BLD_AREA", "UNITS", "RES_AREA",
        "STYLE", "STORIES", "NUM_ROOMS", "LOT_UNITS"]  # fmt: skip
TOWNS = {20: "Barnstable", 36: "Bourne", 41: "Brewster", 55: "Chatham", 75: "Dennis", 86: "Eastham", 96: "Falmouth",
         126: "Harwich", 172: "Mashpee", 224: "Orleans", 242: "Provincetown", 261: "Sandwich", 300: "Truro",
         318: "Wellfleet", 351: "Yarmouth"}  # fmt: skip


def main(src: str, gdb: str, out: str) -> None:
    Path(out).mkdir(parents=True, exist_ok=True)
    pars, recs = [], []
    for tid, town in TOWNS.items():
        d = glob.glob(f"{src}/L3_SHP_M{tid:03d}_*")[0]
        a = glob.glob(f"{d}/**/*Assess*.dbf", recursive=True)[0]
        r = pyogrio.read_dataframe(a, columns=KEEP, read_geometry=False)
        r["town_id"] = tid
        luts = glob.glob(f"{d}/**/*UC_LUT*.dbf", recursive=True)
        if luts:
            u = pyogrio.read_dataframe(luts[0], read_geometry=False).drop_duplicates("USE_CODE")
            r = r.merge(u[["USE_CODE", "USE_DESC"]], on="USE_CODE", how="left")
        recs.append(r)
        p = pyogrio.read_dataframe(glob.glob(f"{d}/**/*TaxPar*.shp", recursive=True)[0], columns=["LOC_ID", "POLY_TYPE"])
        p = p[p.POLY_TYPE.isin(["FEE", "TAX"])].to_crs(6348)
        p["geometry"] = p.geometry.make_valid()
        p = p.dissolve("LOC_ID", as_index=False)  # a few parcels come in several polygons
        p["town_id"], p["town"] = tid, town
        pars.append(p)
    parcels = gpd.GeoDataFrame(pd.concat(pars, ignore_index=True), crs=6348)
    records = pd.concat(recs, ignore_index=True)
    parcels["area_m2"] = parcels.area
    parcels.to_parquet(f"{out}/parcels.parquet")
    records.to_parquet(f"{out}/records.parquet")
    dup = int(parcels.LOC_ID.duplicated().sum())
    print("parcels", len(parcels), "duplicate LOC_ID", dup, "| records", len(records))

    layer = next(n for n, g in pyogrio.list_layers(gdb) if g and "olygon" in g)
    info = pyogrio.read_info(gdb, layer=layer)
    print("structures layer", layer, info["features"], info["crs"], list(info["fields"]))
    box = tuple(parcels.to_crs(info["crs"]).total_bounds)
    s = pyogrio.read_dataframe(gdb, layer=layer, bbox=box).to_crs(6348)
    s["geometry"] = s.geometry.make_valid()
    hit = s.sindex.query(parcels.geometry, predicate="intersects")[1]
    s = s.iloc[sorted(set(hit))].reset_index(drop=True)
    s.to_parquet(f"{out}/structures.parquet")
    print("structures on Cape parcels", len(s))
    for c in s.columns:
        if c != "geometry" and s[c].nunique() < 40:
            print(c, s[c].value_counts(dropna=False).head(12).to_dict())


if __name__ == "__main__":
    main(*sys.argv[1:4])
