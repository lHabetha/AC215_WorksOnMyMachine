"""Named regions and AEF tile selection.

A region is a rough WGS84 box, not a boundary: every tile touching it counts."""

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from earthgrep.aef import load_index, s3_to_https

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


def tiles_in(cache_dir: Path, year: int, bbox: BBox) -> list[TileRef]:
    from shapely.geometry import box

    idx = load_index(cache_dir)
    hit = idx[(idx.year == year) & idx.intersects(box(*bbox))]
    return sorted(
        (TileRef(Path(p).stem, z, s3_to_https(p)) for p, z in zip(hit.path, hit.utm_zone, strict=True)),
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
