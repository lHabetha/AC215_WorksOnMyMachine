"""Regions of the cluster index: by default US states (48 contiguous + DC) from the US Census cartographic boundary
file; with a regions file (GeoParquet with columns region, geometry; see regionsets.py) any set of regions worldwide.

Region ids are "US-" + the postal code (US-MA). Region number 0 is US-NONE: cells outside every state polygon
(ocean, Great Lakes, Canada, Mexico). They are kept in their own shard but not served. The cartographic boundary
files are clipped to the shoreline, so coastal water is US-NONE rather than part of a state.

Each tile's 40 m grid is labelled by rasterizing the state polygons (cell centre inside the polygon, rasterio's
default all_touched=False); no per-cell point-in-polygon.
"""

from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from affine import Affine

if TYPE_CHECKING:
    import geopandas as gpd

# 1:5,000,000 cartographic boundary states, 2024 vintage (public domain).
CENSUS_STATES_5M_URL = "https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_state_5m.zip"
NOT_CONUS = {"AK", "HI", "PR", "VI", "GU", "MP", "AS"}
NONE = "US-NONE"
NONE_WORLD = "NONE"  # region 0 of a build from a regions file
REGIONS_FILE_ENV = "EARTHGREP_REGIONS_FILE"  # read by the extract worker processes (tiles._states)
DROP_NONE_ENV = "EARTHGREP_DROP_NONE"  # "1": extract drops cells outside every region (they are never written)


def conus_states(cache_dir: Path) -> gpd.GeoDataFrame:
    """48 contiguous states + DC in WGS84, columns region (US-XX) and geometry, sorted by region."""
    import geopandas as gpd
    import requests

    path = Path(cache_dir) / "census" / Path(CENSUS_STATES_5M_URL).name
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        r = requests.get(CENSUS_STATES_5M_URL, timeout=300)
        r.raise_for_status()
        path.write_bytes(r.content)
    st = gpd.read_file(f"zip://{path}").to_crs(4326)
    st = st[~st.STUSPS.isin(NOT_CONUS)]
    out = gpd.GeoDataFrame({"region": "US-" + st.STUSPS.values}, geometry=st.geometry.values, crs=4326)
    return gpd.GeoDataFrame(out.sort_values("region").reset_index(drop=True))


def load_regions(cache_dir: Path, regions_file: str | None = None) -> tuple[gpd.GeoDataFrame, str]:
    """(regions sorted by id, name of region 0). Without a file: the CONUS states and US-NONE."""
    if not regions_file:
        return conus_states(cache_dir), NONE
    import geopandas as gpd

    g = gpd.read_parquet(regions_file)[["region", "geometry"]].to_crs(4326)
    if g.region.duplicated().any():
        raise ValueError(f"{regions_file}: duplicate region ids")
    if len(g) >= 65_535:
        raise ValueError(f"{regions_file}: {len(g)} regions do not fit the uint16 region number")
    return gpd.GeoDataFrame(g.sort_values("region").reset_index(drop=True)), NONE_WORLD


def region_codes(states: gpd.GeoDataFrame, none: str = NONE) -> list[str]:
    """Index = the uint16 stored per cell: 0 = the none region, then the regions in sorted order."""
    return [none, *states.region.tolist()]


def rasterize_regions(
    states: gpd.GeoDataFrame, epsg: int, transform: tuple[float, ...], height: int, width: int
) -> np.ndarray:
    """uint16 (height, width) region number of each cell of a tile grid, rows in the order of `transform`.

    AEF tiles are stored south-up (e > 0). The polygons are rasterized on the equivalent north-up grid and the rows
    flipped back, so the result does not depend on how GDAL treats a positive pixel height."""
    from pyproj import Transformer
    from rasterio.features import rasterize
    from shapely.geometry import box

    a, b, c, d, e, f = transform[:6]
    north_up = e > 0
    tf = Affine(a, b, c, d, -e, f + e * height) if north_up else Affine(a, b, c, d, e, f)
    # tile footprint in WGS84 (corners plus a margin) to pick the states worth reprojecting
    xs = [tf.c, tf.c + tf.a * width]
    ys = [tf.f, tf.f + tf.e * height]
    to_ll = Transformer.from_crs(epsg, 4326, always_xy=True)
    lon, lat = to_ll.transform([xs[0], xs[1], xs[1], xs[0]], [ys[0], ys[0], ys[1], ys[1]])
    near = states[states.intersects(box(min(lon) - 0.2, min(lat) - 0.2, max(lon) + 0.2, max(lat) + 0.2))]
    out = np.zeros((height, width), np.uint16)
    if len(near):
        codes = {r: i for i, r in enumerate(region_codes(states))}
        geoms = near.to_crs(epsg)
        shapes = [(g, codes[r]) for g, r in zip(geoms.geometry, geoms.region, strict=True)]
        out = rasterize(shapes, out_shape=(height, width), transform=tf, fill=0, dtype="uint16")
    return out[::-1].copy() if north_up else out
