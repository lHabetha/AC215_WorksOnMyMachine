"""US state regions: ids `US-XX`, names, bounding boxes and outlines from the Census 2024 boundary file.

Source: US Census Bureau cartographic boundary file `cb_2024_us_state_5m` (1:5,000,000, public domain), the same
file the cluster index is sharded by (src/index/earthgrep_index/clusters/regionmap.py on milestone2). The package
ships `data/states_2024.geojson.gz`: outlines simplified to 0.002 deg (~200 m) for point-in-state lookups, bboxes
from the full-resolution outlines. Rebuild with `python -m earthgrep_tools build-regions`.

`searchable` = the region has a shard in the index: the 48 contiguous states + DC (not AK, HI, PR, territories).
The boundary file is clipped to the shoreline, so points in coastal water have no region (the index calls these
cells US-NONE and does not serve them).
"""

import gzip
import json
from functools import cache
from pathlib import Path

from pydantic import BaseModel

DATA_FILE = Path(__file__).parent / "data" / "states_2024.geojson.gz"
CENSUS_STATES_5M_URL = "https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_state_5m.zip"
NOT_INDEXED = {"AK", "HI", "PR", "VI", "GU", "MP", "AS"}
CONUS_BBOX = (-125.0, 24.4, -66.9, 49.4)  # west, south, east, north (earthgrep.regions.REGIONS["conus"])


class Region(BaseModel):
    id: str  # "US-MA"
    name: str  # "Massachusetts"
    bbox: tuple[float, float, float, float]  # west, south, east, north (WGS84)
    searchable: bool  # has a shard in the cluster index


@cache
def _load() -> tuple[list[Region], dict]:
    fc = json.loads(gzip.decompress(DATA_FILE.read_bytes()))
    regions = [
        Region(
            id=f["properties"]["id"],
            name=f["properties"]["name"],
            bbox=tuple(f["properties"]["bbox"]),
            searchable=f["properties"]["searchable"],
        )
        for f in fc["features"]
    ]
    return regions, fc


def regions(searchable_only: bool = False) -> list[Region]:
    """All Census 2024 states and territories (56), sorted by id; `searchable_only` = the 49 index shards."""
    rs = _load()[0]
    return [r for r in rs if r.searchable] if searchable_only else list(rs)


def get_region(region_id: str) -> Region:
    """Region by id ("US-MA"); also accepts "MA", a full name ("Massachusetts") and lower case."""
    q = region_id.strip().upper()
    for r in _load()[0]:
        if q in (r.id, r.id[3:], r.name.upper()):
            return r
    raise KeyError(f"unknown region {region_id!r}; use ids like 'US-MA' (see regions())")


@cache
def _tree() -> tuple[object, list[str]]:
    from shapely import STRtree
    from shapely.geometry import shape

    fc = _load()[1]
    geoms = [shape(f["geometry"]) for f in fc["features"]]
    return STRtree(geoms), [f["properties"]["id"] for f in fc["features"]]


def region_of(lon: float, lat: float) -> str | None:
    """The region id containing the point (simplified outlines), None outside every state (water, abroad)."""
    from shapely import STRtree
    from shapely.geometry import Point

    tree, ids = _tree()
    assert isinstance(tree, STRtree)
    hits = tree.query(Point(lon, lat), predicate="intersects")
    return ids[int(min(hits))] if len(hits) else None


def build_states_file(zip_path: Path, out: Path = DATA_FILE, tolerance_deg: float = 0.002) -> Path:
    """Write the packaged GeoJSON (gzip) from a downloaded cb_2024_us_state_5m.zip."""
    import geopandas as gpd
    import shapely
    from shapely.geometry import mapping

    st = gpd.read_file(f"zip://{zip_path}").to_crs(4326).sort_values("STUSPS")
    feats = []
    for row in st.itertuples():
        g = shapely.set_precision(row.geometry.simplify(tolerance_deg, preserve_topology=True), 1e-4)
        feats.append(
            {
                "type": "Feature",
                "properties": {
                    "id": f"US-{row.STUSPS}",
                    "name": row.NAME,
                    "bbox": [round(v, 4) for v in row.geometry.bounds],
                    "searchable": row.STUSPS not in NOT_INDEXED,
                },
                "geometry": mapping(g),
            }
        )
    fc = {"type": "FeatureCollection", "source": CENSUS_STATES_5M_URL, "simplify_deg": tolerance_deg, "features": feats}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(gzip.compress(json.dumps(fc, separators=(",", ":")).encode(), mtime=0))
    return out
