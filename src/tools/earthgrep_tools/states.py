"""Regions: the 590 region files of the cluster index (43 countries), with ids, names, bounding boxes and outlines.

Source: the world build's regions.parquet (src/index/earthgrep_index/clusters/regionsets.py, set "americas-europe"):
US Census cb_2024_us_state_5m states + DC, elsewhere geoBoundaries gbOpen ADM1 units (ADM2 for Italy) or whole
countries. Ids as in the index: "US-MA", "DE-BY", "NL" (a whole country). The package ships
`data/regions.geojson.gz`: outlines simplified to 0.002 deg (~200 m) for point-in-region lookups, bboxes from the
full-resolution outlines. Rebuild with `python -m earthgrep_tools build-regions regions.parquet` (a parquet written by
regionsets.py, which carries the `name` column).

`searchable` = the region has a file in the index (all 590). `conus` = the 48 contiguous states + DC: what "CONUS"
(no region, no bbox) means in osm_find. The outlines are clipped to the shoreline, so points in coastal water have no
region. Bare two-letter codes are US states ("MA", "CA" = California); a country is its name ("Canada") or its ISO2
code when that is not also a US state ("NL", "BR"), see country_regions().
"""

import gzip
import json
import unicodedata
from collections.abc import Iterable
from functools import cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel

DATA_FILE = Path(__file__).parent / "data" / "regions.geojson.gz"
NOT_CONUS = {"US-AK", "US-HI"}
CONUS_BBOX = (-125.0, 24.4, -66.9, 49.4)  # west, south, east, north (earthgrep.regions.REGIONS["conus"])
# The 43 countries of the index (regionsets.AMERICAS_EUROPE), ISO2 -> English name.
COUNTRY_NAMES = {
    "AR": "Argentina", "AT": "Austria", "BE": "Belgium", "BO": "Bolivia", "BR": "Brazil", "BZ": "Belize",
    "CA": "Canada", "CH": "Switzerland", "CL": "Chile", "CO": "Colombia", "CR": "Costa Rica", "CZ": "Czechia",
    "DE": "Germany", "DK": "Denmark", "EC": "Ecuador", "ES": "Spain", "FI": "Finland", "FR": "France",
    "GB": "United Kingdom", "GF": "French Guiana", "GR": "Greece", "GT": "Guatemala", "GY": "Guyana",
    "HN": "Honduras", "HU": "Hungary", "IE": "Ireland", "IT": "Italy", "MX": "Mexico", "NI": "Nicaragua",
    "NL": "Netherlands", "NO": "Norway", "PA": "Panama", "PE": "Peru", "PL": "Poland", "PT": "Portugal",
    "PY": "Paraguay", "RO": "Romania", "SE": "Sweden", "SR": "Suriname", "SV": "El Salvador",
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
    """The index's regions (590), sorted by id; optionally only one country's (ISO2)."""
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
def _shapes() -> dict[str, Any]:
    """Region id -> its outline as a shapely geometry (simplified, as packaged)."""
    from shapely.geometry import shape

    return {f["properties"]["id"]: shape(f["geometry"]) for f in _load()[1]["features"]}


@cache
def _tree() -> tuple[object, list[str]]:
    from shapely import STRtree

    shapes = _shapes()
    return STRtree(list(shapes.values())), list(shapes)


def region_of(lon: float, lat: float) -> str | None:
    """The region id containing the point (simplified outlines), None outside every region (water, elsewhere)."""
    from shapely import STRtree
    from shapely.geometry import Point

    tree, ids = _tree()
    assert isinstance(tree, STRtree)
    hits = tree.query(Point(lon, lat), predicate="intersects")
    return ids[int(min(hits))] if len(hits) else None


OUTLINE_POINTS = 8000  # an outline for the map stays under this many points (~250 KB of GeoJSON)


def outline(region_ids: Iterable[str]) -> dict[str, Any] | None:
    """The area a whole-region search scans, for the map: the union of those regions' outlines (the shoreline-clipped
    outlines the index's region files were cut from) as one GeoJSON (Multi)Polygon. Simplified to ~1/2,000 of its
    width (Massachusetts ~200 m, the lower 48 ~3 km), so it is exact at the zoom that shows the whole scope; islands
    smaller than that are left out. None for no known region. Ids are expanded region ids ("US-MA", not "US")."""
    return _outline(tuple(sorted(set(region_ids))))


@cache
def _outline(ids: tuple[str, ...]) -> dict[str, Any] | None:
    import shapely
    from shapely.geometry import mapping

    shapes = _shapes()
    parts = [shapes[r] for r in ids if r in shapes]
    if not parts:
        return None
    w, s, e, n = shapely.total_bounds(parts)
    tol = max(0.002, max(e - w, n - s) / 2000)
    while True:
        polys = [p for g in parts for p in getattr(g, "geoms", [g]) if p.area >= (2 * tol) ** 2]
        merged = shapely.union_all(shapely.simplify(polys, tol, preserve_topology=True), grid_size=tol / 4)
        merged = shapely.MultiPolygon([p for p in getattr(merged, "geoms", [merged]) if p.area >= (2 * tol) ** 2])
        if shapely.get_num_coordinates(merged) <= OUTLINE_POINTS:
            break
        tol *= 2
    geom = merged.geoms[0] if len(merged.geoms) == 1 else merged
    return _rounded(dict(mapping(geom)))


def _rounded(g: Any) -> Any:
    """GeoJSON with coordinates to 4 decimals (~10 m): shorter, and the same at any zoom the outline is drawn for."""
    if isinstance(g, dict):
        return {k: _rounded(v) for k, v in g.items()}
    if isinstance(g, (list, tuple)):
        return [_rounded(v) for v in g]
    return round(g, 4) if isinstance(g, float) else g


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
