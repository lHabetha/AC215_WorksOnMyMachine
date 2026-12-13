"""Build energy_us.gpkg: US energy assets with capacity, build year and footprint, ready for PostGIS (energy.sh).

Inputs (all public domain, US federal):
  EIA-860M monthly generator inventory   https://www.eia.gov/electricity/data/eia860m/  (october_generator2026.xlsx)
  USPVDB v4.0 (USGS/LBNL)                https://energy.usgs.gov/uspvdb/                 (uspvdb_v4_0_20260414.geojson)
  USWTDB V9.1 (USGS/LBNL/ACP)            https://energy.usgs.gov/uswtdb/                 (uswtdb_V9_1_20260928.csv)
  EIA-861M small-scale solar + net metering https://www.eia.gov/electricity/data/eia861m/ (state totals only)

Layers written:
  assets       one row per EIA plant x category (operating and planned); point geometry (EIA coordinates)
  footprints   asset_id -> polygon: USPVDB outline (solar) or turbine hull (wind); OSM outlines are added in SQL
  turbines     every USWTDB turbine (point) with kW, rotor, hub height, year, project, EIA id
  state_totals no geometry: rooftop solar MW by sector, net-metered batteries (EIA-861M), per state

Run:  uvx --with geopandas --with pyogrio --with openpyxl --with shapely --with pyproj \
        python -I infra/aws/osm/energy_build.py <datadir> <out.gpkg>
"""

import json
import sys
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import MultiPoint

DATA = Path(sys.argv[1])
OUT = Path(sys.argv[2])
VERSION = "2026-12"

# EIA technology -> Earthgrep category (the query vocabulary). One asset per plant x category.
CATEGORY = {
    "Solar Photovoltaic": "solar_pv",
    "Solar Thermal with Energy Storage": "solar_thermal",
    "Solar Thermal without Energy Storage": "solar_thermal",
    "Onshore Wind Turbine": "wind_onshore",
    "Offshore Wind Turbine": "wind_offshore",
    "Batteries": "battery",
    "Flywheels": "storage_other",
    "Natural Gas with Compressed Air Storage": "storage_other",
    "Hydroelectric Pumped Storage": "pumped_storage",
    "Conventional Hydroelectric": "hydro",
    "Nuclear": "nuclear",
    "Conventional Steam Coal": "coal",
    "Coal Integrated Gasification Combined Cycle": "coal",
    "Natural Gas Fired Combined Cycle": "gas_combined_cycle",
    "Natural Gas Fired Combustion Turbine": "gas_turbine",
    "Natural Gas Internal Combustion Engine": "gas_engine",
    "Natural Gas Steam Turbine": "gas_steam",
    "Other Natural Gas": "gas_other",
    "Petroleum Liquids": "petroleum",
    "Petroleum Coke": "petroleum",
    "Geothermal": "geothermal",
    "Wood/Wood Waste Biomass": "biomass",
    "Other Waste Biomass": "biomass",
    "Municipal Solid Waste": "waste_to_energy",
    "Landfill Gas": "landfill_gas",
    "Other Gases": "other",
    "All Other": "other",
}


def eia_sheet(name: str) -> pd.DataFrame:
    df = pd.read_excel(DATA / "eia860m/october_generator2026.xlsx", sheet_name=name, header=2)
    df = df[pd.to_numeric(df["Plant ID"], errors="coerce").notna()].copy()
    df["Plant ID"] = df["Plant ID"].astype(int)
    for c in [
        "Nameplate Capacity (MW)",
        "Latitude",
        "Longitude",
        "Nameplate Energy Capacity (MWh)",
        "DC Net Capacity (MW)",
        "Operating Year",
        "Planned Operation Year",
        "Operating Month",
        "Retirement Year",
    ]:
        if c in df:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df[df["Technology"].notna()]
    df["category"] = df["Technology"].map(CATEGORY).fillna("other")
    return df


op = eia_sheet("Operating")
pl = eia_sheet("Planned")
rt = eia_sheet("Retired")


def assets_from(df: pd.DataFrame, status: str) -> pd.DataFrame:
    year_col = "Planned Operation Year" if status == "planned" else "Operating Year"
    g = df.groupby(["Plant ID", "category"], as_index=False).agg(
        name=("Plant Name", "first"),
        state=("Plant State", "first"),
        county=("County", "first"),
        lat=("Latitude", "first"),
        lon=("Longitude", "first"),
        technology_eia=("Technology", lambda s: "; ".join(sorted({str(v) for v in s if pd.notna(v)}))),
        capacity_mw=("Nameplate Capacity (MW)", "sum"),
        generators=("Generator ID", "size"),
        first_year=(year_col, "min"),
        latest_year=(year_col, "max"),
        balancing_authority=("Balancing Authority Code", "first"),
        sector=("Sector", "first"),
        **(
            {
                "capacity_mw_dc": ("DC Net Capacity (MW)", "sum"),
                "storage_mwh": ("Nameplate Energy Capacity (MWh)", "sum"),
            }
            if status != "planned"
            else {"planned_status": ("Status", "first")}
        ),
        **({"retired_year": ("Retirement Year", "max")} if status == "retired" else {}),
    )
    g["status"] = status
    return g


a = pd.concat([assets_from(op, "operating"), assets_from(pl, "planned"), assets_from(rt, "retired")], ignore_index=True)
a = a.rename(columns={"Plant ID": "eia_plant_id"})
a["asset_id"] = (
    "eia:" + a.eia_plant_id.astype(str) + ":" + a.category + np.where(a.status == "operating", "", ":" + a.status)
)
for c in ["capacity_mw_dc", "storage_mwh"]:
    a[c] = a[c].replace(0, np.nan)
a["duration_h"] = (a.storage_mwh / a.capacity_mw).round(2)
a["capacity_source"] = "EIA-860M Oct 2026"
a["capacity_is_estimate"] = False
a["year_source"] = np.where(a.status == "planned", "EIA-860M planned year", "EIA-860M operating year")

# ---- USPVDB: solar footprints (linked by eia_id) ----
z = zipfile.ZipFile(DATA / "uspvdb/uspvdb.zip")
pv = gpd.read_file(z.open(next(n for n in z.namelist() if n.endswith(".geojson")))).to_crs(4326)
pv_attr = pv.groupby("eia_id").agg(
    uspvdb_ids=("case_id", lambda s: ",".join(map(str, s))),
    uspvdb_mwac=("p_cap_ac", "sum"),
    uspvdb_mwdc=("p_cap_dc", "sum"),
    mounting=("p_axis", "first"),
    uspvdb_year=("p_year", "min"),
    agrivoltaic=("p_agrivolt", "first"),
    battery_onsite=("p_battery", "first"),
)
pv_attr.index = pv_attr.index.astype(int)
solar = a.category.eq("solar_pv") & a.status.eq("operating")
a = a.merge(pv_attr, left_on="eia_plant_id", right_index=True, how="left")
a.loc[~solar, pv_attr.columns] = np.nan
pv["asset_id"] = "eia:" + pv.eia_id.astype(int).astype(str) + ":solar_pv"
fp_pv = pv.dissolve("asset_id").reset_index()[["asset_id", "geometry"]]
fp_pv = fp_pv[fp_pv.asset_id.isin(a.asset_id)]
fp_pv["footprint_source"] = "USPVDB v4.0"

# ---- USWTDB: turbines and wind-farm hulls ----
z = zipfile.ZipFile(DATA / "uswtdb/uswtdb.zip")
w = pd.read_csv(z.open(next(n for n in z.namelist() if n.endswith(".csv"))), low_memory=False)
tur = gpd.GeoDataFrame(
    w[
        [
            "case_id",
            "eia_id",
            "t_state",
            "p_name",
            "p_year",
            "p_tnum",
            "p_cap",
            "t_manu",
            "t_model",
            "t_cap",
            "t_hh",
            "t_rd",
            "t_ttlh",
            "t_offshore",
            "t_conf_loc",
            "t_img_date",
        ]
    ].copy(),
    geometry=gpd.points_from_xy(w.xlong, w.ylat),
    crs=4326,
)
wl = tur.dropna(subset=["eia_id"]).copy()
wl["eia_id"] = wl.eia_id.astype(int)
w_attr = wl.groupby("eia_id").agg(
    turbines=("case_id", "size"),
    uswtdb_mw=("t_cap", lambda s: s.sum() / 1000),
    turbine_kw_mean=("t_cap", "mean"),
    rotor_m=("t_rd", "median"),
    hub_m=("t_hh", "median"),
    uswtdb_project=("p_name", "first"),
    uswtdb_year=("p_year", "min"),
)
wind = a.category.isin(["wind_onshore", "wind_offshore"]) & a.status.eq("operating")
a = a.merge(w_attr, left_on="eia_plant_id", right_index=True, how="left")
a.loc[~wind, w_attr.columns] = np.nan
hull_rows = []
for eid, grp in wl.groupby("eia_id"):
    cat = "wind_offshore" if (grp.t_offshore == 1).any() else "wind_onshore"
    pts = MultiPoint(list(grp.geometry))
    r = float(np.nanmedian(grp.t_rd)) / 2 if grp.t_rd.notna().any() else 50.0
    # hull of the turbines, buffered by one rotor radius (degrees ~ metres / 111 km)
    hull_rows.append(
        {
            "asset_id": f"eia:{eid}:{cat}",
            "geometry": pts.convex_hull.buffer(r / 111_000),
            "footprint_source": "USWTDB turbine hull",
        }
    )
fp_w = gpd.GeoDataFrame(hull_rows, crs=4326)
fp_w = fp_w[fp_w.asset_id.isin(a.asset_id)]
fp = gpd.GeoDataFrame(pd.concat([fp_pv, fp_w], ignore_index=True), crs=4326)

# ---- state totals (EIA-861M, Sep 2026): rooftop solar and net-metered batteries ----
n = pd.read_excel(DATA / "eia861m/net_metering2026.xlsx", sheet_name="Monthly_Totals-States", header=None, skiprows=4)
n = n[pd.to_numeric(n[0], errors="coerce").notna()].copy()
n["ym"] = n[0].astype(int) * 100 + n[1].astype(int)
n = n.sort_values("ym").groupby(2).tail(1)
num = lambda c: pd.to_numeric(n[c], errors="coerce").values  # noqa: E731
nm = pd.DataFrame(
    {
        "state": n[2].values,
        "netmetering_month": n["ym"].values,
        "netmetered_pv_mw": num(8),
        "netmetered_pv_customers": num(13),
        "battery_pv_paired_mw": num(43),
        "battery_pv_paired_installs": num(48),
        "battery_pv_paired_mwh_reported": num(53),
        "battery_unpaired_mw": num(58),
    }
)
s = pd.read_excel(DATA / "eia861m/small_scale_solar_2026.xlsx", sheet_name="Current Month", header=None, skiprows=3)
s = s[pd.to_numeric(s[0], errors="coerce").notna()]
ss = pd.DataFrame(
    {
        "state": s[2].values,
        "smallscale_month": (s[0].astype(int) * 100 + s[1].astype(int)).values,
        "rooftop_solar_mw_residential": pd.to_numeric(s[4], errors="coerce").values,
        "rooftop_solar_mw_commercial": pd.to_numeric(s[5], errors="coerce").values,
        "rooftop_solar_mw_industrial": pd.to_numeric(s[6], errors="coerce").values,
        "rooftop_solar_mw_total": pd.to_numeric(s[7], errors="coerce").values,
    }
)
st = ss[ss.state != "US"].merge(nm, on="state", how="outer")
st["source"] = "EIA-861M Sep 2026"

# ---- write ----
cols = [
    "asset_id",
    "eia_plant_id",
    "name",
    "state",
    "county",
    "category",
    "technology_eia",
    "status",
    "planned_status",
    "capacity_mw",
    "capacity_mw_dc",
    "storage_mwh",
    "duration_h",
    "generators",
    "first_year",
    "latest_year",
    "retired_year",
    "capacity_source",
    "capacity_is_estimate",
    "year_source",
    "balancing_authority",
    "sector",
    "uspvdb_ids",
    "uspvdb_mwac",
    "uspvdb_mwdc",
    "mounting",
    "uspvdb_year",
    "agrivoltaic",
    "battery_onsite",
    "turbines",
    "uswtdb_mw",
    "turbine_kw_mean",
    "rotor_m",
    "hub_m",
    "uswtdb_project",
    "uswtdb_year",
    "lat",
    "lon",
]
a = a[cols]
for c in ["capacity_mw", "capacity_mw_dc", "storage_mwh", "uspvdb_mwac", "uspvdb_mwdc", "uswtdb_mw", "turbine_kw_mean"]:
    a[c] = a[c].astype(float).round(3)
for c in ["first_year", "latest_year", "retired_year", "generators", "turbines", "uspvdb_year", "uswtdb_year"]:
    a[c] = a[c].astype("Int64")
has_xy = a.lat.notna() & a.lon.notna() & np.isfinite(a.lat.astype(float)) & np.isfinite(a.lon.astype(float))
ag = gpd.GeoDataFrame(a, geometry=gpd.GeoSeries([None] * len(a), index=a.index, crs=4326), crs=4326)
ag.loc[has_xy, "geometry"] = gpd.points_from_xy(a.lon[has_xy], a.lat[has_xy], crs=4326)
OUT.unlink(missing_ok=True)
ag.to_file(OUT, layer="assets", driver="GPKG")
fp.to_file(OUT, layer="footprints", driver="GPKG")
tur.to_file(OUT, layer="turbines", driver="GPKG")
gpd.GeoDataFrame(st, geometry=gpd.GeoSeries([None] * len(st), crs=4326)).to_file(
    OUT, layer="state_totals", driver="GPKG"
)
summary = {
    "version": VERSION,
    "assets": len(ag),
    "operating": int((ag.status == "operating").sum()),
    "planned": int((ag.status == "planned").sum()),
    "retired": int((ag.status == "retired").sum()),
    "operating_mw": round(float(ag.loc[ag.status == "operating", "capacity_mw"].sum())),
    "footprints": len(fp),
    "footprints_by_source": fp.footprint_source.value_counts().to_dict(),
    "turbines": len(tur),
    "state_rows": len(st),
    "by_category": ag[ag.status == "operating"]
    .groupby("category")
    .capacity_mw.agg(["size", "sum"])
    .round(0)
    .astype(int)
    .to_dict("index"),
}
Path(str(OUT) + ".summary.json").write_text(json.dumps(summary, indent=1))
print(json.dumps(summary, indent=1))
