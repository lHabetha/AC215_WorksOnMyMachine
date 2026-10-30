"""Solar footprints (USPVDB v4, OSM outlines) as 40 m cell ids, so truth and scores join on ids (plan §6.1, §6.3).

A footprint's cells are the 40 m cells whose centre lies inside it (D6 grid: col = floor((E - 160) / 40),
row = floor(N / 40) in the zone's UTM CRS); a footprint too small to hold a centre gets the cell under its
representative point. `cells_buf` uses the footprint buffered by one cell (40 m), the D11/D18 tolerance. Near a zone
edge the build may hold a place under the neighbouring zone (D14), so ids are made for both zones there; callers keep
the ids that exist in the index.

Labels on the VM: s3://earthgrep-data-094028239533-usw2/research/anthony/labels/ synced to $EG_LABELS
(default /data/labels), the same files as data/labels/ on a laptop (`python -m earthgrep_labels`).
"""

import os
from pathlib import Path

import geopandas as gpd
import numpy as np
import shapely

from earthgrep.grid import E0, Cell, pack

LABELS = Path(os.environ.get("EG_LABELS", "/data/labels"))
LEVEL_M = 40
STATES_NE = ("ME", "NH", "VT", "MA", "RI", "CT")
STATES_SEED = ("NY", "NJ", "PA")


def utm_zone(lon: float) -> int:
    return int((lon + 180) // 6) + 1


def zone_cells(geom: shapely.Geometry, zone: int) -> np.ndarray:
    """Packed ids (uint64) of the 40 m cells of a UTM-zone geometry (northern hemisphere)."""
    minx, miny, maxx, maxy = geom.bounds
    cols = np.arange(np.floor((minx - E0) / LEVEL_M), np.floor((maxx - E0) / LEVEL_M) + 1, dtype=np.int64)
    rows = np.arange(np.floor(miny / LEVEL_M), np.floor(maxy / LEVEL_M) + 1, dtype=np.int64)
    cc, rr = np.meshgrid(cols, rows)
    xs, ys = E0 + (cc + 0.5) * LEVEL_M, (rr + 0.5) * LEVEL_M
    inside = shapely.contains_xy(geom, xs, ys)
    if not inside.any():
        p = geom.representative_point()
        inside = (cc == np.floor((p.x - E0) / LEVEL_M)) & (rr == np.floor(p.y / LEVEL_M))
    head = np.int64(pack(Cell(zone, False, LEVEL_M, 0, 0)))
    return (head | (rr[inside] << 24) | cc[inside]).astype(np.uint64)


def footprints(source: str = "uspvdb", states: tuple[str, ...] = STATES_NE) -> gpd.GeoDataFrame:
    """Facilities with columns facility_id, state, year, area_ha, geometry (WGS84), cells, cells_buf."""
    if source == "uspvdb":
        g = gpd.read_parquet(LABELS / "uspvdb" / "v4_0_20260414.parquet")
    elif source == "osm":
        g = gpd.pd.concat(
            [gpd.read_parquet(LABELS / "osm" / "solar" / f"{s}.parquet") for s in states], ignore_index=True
        )
    else:
        raise ValueError(f"unknown source {source!r}")
    g = g[g["state"].isin(states)].to_crs(4326).reset_index(drop=True)
    cells, cells_buf = [], []
    for geom in g.geometry:
        c, b = [], []
        lon = geom.centroid.x
        zones = {utm_zone(lon)}
        edge = (utm_zone(lon) - 1) * 6 - 180  # western edge of the zone band
        if lon - edge < 0.05:
            zones.add(utm_zone(lon) - 1)
        elif edge + 6 - lon < 0.05:
            zones.add(utm_zone(lon) + 1)
        for z in sorted(zones):
            u = gpd.GeoSeries([geom], crs=4326).to_crs(32600 + z).iloc[0]
            c.append(zone_cells(u, z))
            b.append(zone_cells(u.buffer(LEVEL_M), z))
        cells.append(np.unique(np.concatenate(c)))
        cells_buf.append(np.unique(np.concatenate(b)))
    g["cells"] = cells
    g["cells_buf"] = cells_buf
    return g
