"""Regions: the 581 region files of the cluster index (49 countries), with ids, names, bounding boxes and outlines.

Source: the 2025 recluster's regions.parquet (Nov 2026: the world build's set "americas-europe" minus Romania and
Greece, plus set "europe-added-2026-11"; src/index/earthgrep_index/clusters/regionsets.py):
US Census cb_2024_us_state_5m states + DC, elsewhere geoBoundaries gbOpen ADM1 units (ADM2 for Italy) or whole
countries. Ids as in the index: "US-MA", "DE-BY", "NL" (a whole country). The package ships
`data/regions.geojson.gz`: outlines simplified to 0.002 deg (~200 m) for point-in-region lookups, bboxes from the
full-resolution outlines. Rebuild with `python -m earthgrep_tools build-regions regions.parquet` (a parquet written by
regionsets.py, which carries the `name` column).

`searchable` = the region has a file in the index (all 581). `conus` = the 48 contiguous states + DC: what "CONUS"
(no region, no bbox) means in osm_find. The outlines are clipped to the shoreline, so points in coastal water have no
region. Bare two-letter codes are US states ("MA", "CA" = California); a country is its name ("Canada") or its ISO2
code when that is not also a US state ("NL", "BR"), see country_regions().
"""

import gzip
import json
import unicodedata
from functools import cache
from pathlib import Path

from pydantic import BaseModel

DATA_FILE = Path(__file__).parent / "data" / "regions.geojson.gz"
NOT_CONUS = {"US-AK", "US-HI"}
CONUS_BBOX = (-125.0, 24.4, -66.9, 49.4)  # west, south, east, north (earthgrep.regions.REGIONS["conus"])
# The 49 countries of the index (regionsets.AMERICAS_EUROPE_V2), ISO2 -> English name.
COUNTRY_NAMES = {
    "AR": "Argentina", "AT": "Austria", "BE": "Belgium", "BO": "Bolivia", "BR": "Brazil", "BZ": "Belize",
    "CA": "Canada", "CH": "Switzerland", "CL": "Chile", "CO": "Colombia", "CR": "Costa Rica", "CZ": "Czechia",
    "DE": "Germany", "DK": "Denmark", "EC": "Ecuador", "EE": "Estonia", "ES": "Spain", "FI": "Finland",
    "FR": "France", "GB": "United Kingdom", "GF": "French Guiana", "GT": "Guatemala", "GY": "Guyana",
    "HN": "Honduras", "HU": "Hungary", "IE": "Ireland", "IS": "Iceland", "IT": "Italy", "LT": "Lithuania",
    "LU": "Luxembourg", "LV": "Latvia", "MX": "Mexico", "NI": "Nicaragua", "NL": "Netherlands", "NO": "Norway",
    "PA": "Panama", "PE": "Peru", "PL": "Poland", "PT": "Portugal", "PY": "Paraguay", "SE": "Sweden",
    "SI": "Slovenia", "SK": "Slovakia", "SR": "Suriname", "SV": "El Salvador", "UA": "Ukraine",
    "US": "United States", "UY": "Uruguay", "VE": "Venezuela",
}  # fmt: skip


class Region(BaseModel):
    id: str  # "US-MA", "DE-BY", "NL"
    name: str  # "Massachusetts", "Bayern", "Netherlands"
    country: str  # ISO2
    bbox: tuple[float, float, float, float]  # west, south, east, north (WGS84)
    searchable: bool  # has a file in the cluster index
    conus: bool  # one of the 48 contiguous states + DC


def _fold(s: str) -> str:
    """Upper case without accents or surrounding space: "Île-de-France" -> "ILE-DE-FRANCE"."""
    return unicodedata.normalize("NFKD", s.strip()).encode("ascii", "ignore").decode().upper()


@cache
def _load() -> tuple[list[Region], dict]:
    fc = json.loads(gzip.decompress(DATA_FILE.read_bytes()))
    regions = [Region(**{k: f["properties"][k] for k in Region.model_fields}) for f in fc["features"]]
    return regions, fc


def regions(searchable_only: bool = False, country: str | None = None) -> list[Region]:
    """The index's regions (581), sorted by id; optionally only one country's (ISO2)."""
    rs = [r for r in _load()[0] if not searchable_only or r.searchable]
    return [r for r in rs if r.country == country.upper()] if country else rs


def get_region(region_id: str) -> Region:
    """Region by id ("US-MA", "DE-BY", "NL"); also a US state's code ("MA") or any region's name ("Bayern"),
    in any case and with or without accents."""
    q = _fold(region_id)
    rs = _load()[0]
    for r in rs:
        if q == _fold(r.id) or (r.country == "US" and q == r.id[3:]):
            return r
    for r in rs:
        if q == _fold(r.name):
            return r
    raise KeyError(f"unknown region {region_id!r}; use ids like 'US-MA', 'DE-BY' or 'NL' (see regions())")


def country_regions(country: str) -> list[Region]:
    """All regions of a country given by name ("Germany") or ISO2 ("DE" only if no US state has that code: "DE" is
    Delaware). Empty for anything else."""
    q = _fold(country)
    code = next((c for c, n in COUNTRY_NAMES.items() if _fold(n) == q), None)
    if code is None and len(q) == 2 and q in COUNTRY_NAMES and not any(r.id == f"US-{q}" for r in _load()[0]):
        code = q
    return regions(country=code) if code else []


@cache
def _tree() -> tuple[object, list[str]]:
    from shapely import STRtree
    from shapely.geometry import shape

    fc = _load()[1]
    geoms = [shape(f["geometry"]) for f in fc["features"]]
    return STRtree(geoms), [f["properties"]["id"] for f in fc["features"]]


def region_of(lon: float, lat: float) -> str | None:
    """The region id containing the point (simplified outlines), None outside every region (water, elsewhere)."""
    from shapely import STRtree
    from shapely.geometry import Point

    tree, ids = _tree()
    assert isinstance(tree, STRtree)
    hits = tree.query(Point(lon, lat), predicate="intersects")
    return ids[int(min(hits))] if len(hits) else None


def build_regions_file(parquet: Path, out: Path = DATA_FILE, tolerance_deg: float = 0.002) -> Path:
    """Write the packaged GeoJSON (gzip) from the world build's regions.parquet (region, country, name, geometry)."""
    import geopandas as gpd
    import shapely
    from shapely.geometry import mapping

    g = gpd.read_parquet(parquet).to_crs(4326).sort_values("region")
    names = g["name"] if "name" in g.columns else g["region"]
    feats = []
    for row, name in zip(g.itertuples(), names, strict=True):
        geom = shapely.set_precision(row.geometry.simplify(tolerance_deg, preserve_topology=True), 1e-4)
        rid = str(row.region)
        feats.append(
            {
                "type": "Feature",
                "properties": {
                    "id": rid,
                    "name": str(name) if rid.count("-") else COUNTRY_NAMES.get(rid, str(name)),
                    "country": str(row.country),
                    "bbox": [round(v, 4) for v in row.geometry.bounds],
                    "searchable": True,
                    "conus": row.country == "US" and rid not in NOT_CONUS,
                },
                "geometry": mapping(geom),
            }
        )
    fc = {"type": "FeatureCollection", "source": str(parquet.name), "simplify_deg": tolerance_deg, "features": feats}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(gzip.compress(json.dumps(fc, separators=(",", ":")).encode(), mtime=0))
    return out
