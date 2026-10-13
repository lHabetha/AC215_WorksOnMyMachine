"""USPVDB: U.S. Large-Scale Solar Photovoltaic Database (USGS / LBNL), the solar truth set for evaluation.

v4.0 (USPVDB_V4_0_20260414): 6,611 facilities >= 1 MW with array boundaries digitised from imagery and the initial
year of operation (1985 - Q4 2025). Public domain; requested acknowledgement: data from the U.S. Large-Scale Solar
Photovoltaic Database (USGS and LBNL), https://energy.usgs.gov/uspvdb, doi:10.5066/P9IA3TUS.
Field names below are those of the v4.0 GeoJSON (p_year, p_state, p_area in m^2, p_cap_ac in MW).
"""

import io
import zipfile
from pathlib import Path

import geopandas as gpd
import requests

VERSION = "v4_0_20260414"
URL = "https://energy.usgs.gov/uspvdb/assets/data/uspvdbGeoJSON.zip"
ACKNOWLEDGEMENT = (
    "Solar facility data: U.S. Large-Scale Solar Photovoltaic Database (USGS and LBNL), https://energy.usgs.gov/uspvdb"
)
COLUMNS = {
    "case_id": "facility_id",
    "p_name": "name",
    "p_state": "state",
    "p_county": "county",
    "p_year": "year",
    "p_cap_ac": "cap_ac_mw",
    "p_area": "area_m2",
    "p_sys_type": "sys_type",
    "p_img_date": "img_date",
}


def download(cache_dir: Path) -> Path:
    path = Path(cache_dir) / "uspvdb" / "uspvdbGeoJSON.zip"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        r = requests.get(URL, timeout=300)
        r.raise_for_status()
        path.write_bytes(r.content)
    return path


def load(zip_path: Path) -> gpd.GeoDataFrame:
    with zipfile.ZipFile(zip_path) as z:
        (name,) = [n for n in z.namelist() if n.endswith(".geojson")]
        if VERSION not in name:
            raise ValueError(f"expected USPVDB {VERSION}, found {name}; check field names before updating VERSION")
        gdf = gpd.read_file(io.BytesIO(z.read(name)))
    out = gdf[[*COLUMNS, "geometry"]].rename(columns=COLUMNS)
    out["area_ha"] = out.pop("area_m2") / 1e4
    return out.to_crs(4326)


def build(cache_dir: Path, labels_dir: Path) -> Path:
    """Write data/labels/uspvdb/{VERSION}.parquet (GeoParquet, WGS84) and return its path."""
    out = Path(labels_dir) / "uspvdb" / f"{VERSION}.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    load(download(cache_dir)).to_parquet(out)
    return out
