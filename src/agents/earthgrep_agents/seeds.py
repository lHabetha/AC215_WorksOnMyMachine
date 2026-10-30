"""Places (seed candidates) and result sites, and how a result is matched to a seed (moved out of harness.py)."""

from dataclasses import dataclass, field

from earthgrep_agents.geometry import in_geometry, metres

# Seeds are no longer excluded from the search (20 Oct): a result this close to a seed (or inside its outline) is
# that seed, and since every seed was checked with imagery it is confirmed without a second check.
SEED_MATCH_M = 200.0


@dataclass
class Place:
    id: str
    name: str
    lon: float
    lat: float
    source: str
    geometry: dict | None = None  # GeoJSON Polygon/MultiPolygon (OSM areas)
    area_m2: float | None = None
    tags: dict = field(default_factory=dict)
    verdict: dict | None = None
    chip_id: str | None = None


@dataclass
class Site:
    id: str
    lon: float
    lat: float
    similarity: float
    region: str
    cell_count: int
    area_m2: float
    bbox: list[float] | None
    search_rank: int
    search_site_id: str | None = None
    verdict: dict | None = None
    chip_id: str | None = None
    note: str | None = None
    seed_id: str | None = None  # this result is one of the seeds (already checked), so it is confirmed without a check


def is_seed_site(site: Site, seed: Place) -> bool:
    """A result site is one of the seeds when its point lies inside the seed's outline, the seed's point inside the
    site's bbox, or the two points are within SEED_MATCH_M of each other."""
    if in_geometry(site.lon, site.lat, seed.geometry):
        return True
    if site.bbox and site.bbox[0] <= seed.lon <= site.bbox[2] and site.bbox[1] <= seed.lat <= site.bbox[3]:
        return True
    return metres(site.lon, site.lat, seed.lon, seed.lat) <= SEED_MATCH_M
