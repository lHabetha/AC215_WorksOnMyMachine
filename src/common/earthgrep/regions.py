"""Named regions and AEF tile selection.

A region is a rough WGS84 box, not a boundary: every tile touching it counts. `conus_land` is the one exception:
US land inside the CONUS box (Natural Earth 1:110m), the selection of test 6 and pca_spectrum.py
(1,532 tiles in 2024)."""

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

from earthgrep.aef import load_index, tile_url

if TYPE_CHECKING:
    from shapely.geometry.base import BaseGeometry

BBox = tuple[float, float, float, float]  # west, south, east, north

REGIONS: dict[str, BBox] = {
    "conus": (-125.0, 24.4, -66.9, 49.4),
    "california": (-124.5, 32.5, -114.1, 42.0),  # [verify] rough box from memory
    "topaz": (-120.6, 34.9, -119.5, 35.9),  # around Topaz Solar Farm (35.38, -120.06): a few tiles for development
}


@dataclass(frozen=True)
class TileRef:
    tile_id: str
    zone: str
    url: str


NATURAL_EARTH_URL = "https://naturalearth.s3.amazonaws.com/110m_cultural/ne_110m_admin_0_countries.zip"


def tiles_in(cache_dir: Path, year: int, bbox: BBox, source: str = "sourcecoop") -> list[TileRef]:
    from shapely.geometry import box

    return tiles_in_shape(cache_dir, year, box(*bbox), source)


def tiles_in_shape(cache_dir: Path, year: int, shape: BaseGeometry, source: str = "sourcecoop") -> list[TileRef]:
    """Tiles of `year` whose footprint intersects `shape` (WGS84), with HTTPS URLs for the index's mirror."""
    idx = load_index(cache_dir, source)
    hit = idx[(idx.year == year) & idx.intersects(shape)]
    return sorted(
        (TileRef(Path(p).stem, z, tile_url(p)) for p, z in zip(hit.path, hit.utm_zone, strict=True)),
        key=lambda t: (t.zone, t.tile_id),
    )


# US Census cartographic boundary file (1:20M, public domain), downloaded once into cache_dir.
CENSUS_STATES_URL = "https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_state_20m.zip"


def state_shapes(cache_dir: Path) -> dict[str, BaseGeometry]:
    """State outlines in WGS84, keyed by postal code (e.g. 'TX')."""
    import geopandas as gpd
    import requests

    path = Path(cache_dir) / "census" / "cb_2024_us_state_20m.zip"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        r = requests.get(CENSUS_STATES_URL, timeout=120)
        r.raise_for_status()
        path.write_bytes(r.content)
    states = gpd.read_file(f"zip://{path}").to_crs(4326)
    return dict(zip(states.STUSPS, states.geometry, strict=True))


def conus_land(cache_dir: Path) -> BaseGeometry:
    """US land (Natural Earth 1:110m admin-0 "United States of America") clipped to the CONUS box."""
    import geopandas as gpd
    from shapely.geometry import box

    path = Path(cache_dir) / "ne_110m_usa.parquet"
    if not path.exists():
        ne = gpd.read_file(NATURAL_EARTH_URL)
        path.parent.mkdir(parents=True, exist_ok=True)
        ne[ne.ADMIN == "United States of America"][["geometry"]].to_parquet(path)
    return gpd.read_parquet(path).geometry.iloc[0].intersection(box(*REGIONS["conus"]))


@cache
def us_states() -> tuple[dict, ...]:
    """Searchable MS2 regions: the 48 contiguous states + DC as `{id: "US-MA", name, country: "US", bbox}`, from the
    Census 2024 cartographic boundary file (data/us_states.json, generated once; bbox in WGS84). The search service
    also accepts "US" (every state shard)."""
    data = json.loads((Path(__file__).parent / "data" / "us_states.json").read_text())
    return tuple(data["regions"])


def us_region_ids() -> frozenset[str]:
    return frozenset(r["id"] for r in us_states()) | {"US"}
