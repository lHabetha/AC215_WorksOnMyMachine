"""Display outlines of whole-region scopes (the dashed line on the map): Texas, Benelux, "US and Europe".

Only for drawing; a search on whole regions never uses them. data/region_outlines.json.gz holds every index region at
two levels, simplified together so neighbours keep a shared edge (shapely.coverage_simplify): `fine` (0.03 deg, about
3 km) for scopes up to FINE_MAX_KM2, `coarse` (0.1 deg, about 10 km) for larger ones. outline() unions the regions and
closes the slivers between neighbours; 100 ms at worst ("US and Europe"), cached per set of regions, and at most
MAX_BYTES of GeoJSON. ALL has no outline: the whole index is not an area anyone needs drawn.

Antimeridian: only Alaska crosses it. Its Near Islands (east of 180 deg) are left out of the outline, so the line
does not run around the world; the search still covers them.

Rebuild with `python -m earthgrep_tools build-outlines` after the regions change.
"""

import gzip
import json
from functools import cache, lru_cache
from pathlib import Path
from typing import Any

from earthgrep_tools import aliases
from earthgrep_tools.states import DATA_FILE

OUT = Path(__file__).parent / "data" / "region_outlines.json.gz"
LEVELS = {"fine": (0.03, 0.005), "coarse": (0.1, 0.05)}  # tolerance, smallest island kept (both in degrees)
FINE_MAX_KM2 = 1_500_000.0
MAX_BYTES = 200_000
CLOSE_DEG = 0.02  # gaps between neighbours narrower than twice this close
SMALL_HOLE_DEG2 = {"fine": 0.02, "coarse": 1.0}  # holes left by unmatched borders; at continent scale any under 1 deg²
PRECISION = 0.001


def _thin(geom: Any, min_area: float, rid: str) -> Any:
    import shapely

    parts = [p for p in shapely.get_parts(geom) if not (rid == "US-AK" and p.bounds[0] > 0)]
    keep = [p for p in parts if p.area >= min_area] or [max(parts, key=lambda p: p.area)]
    return shapely.union_all(keep)


def build(out: Path = OUT) -> Path:
    import shapely
    from shapely.geometry import mapping, shape

    feats = json.loads(gzip.decompress(DATA_FILE.read_bytes()))["features"]
    ids = [f["properties"]["id"] for f in feats]
    geoms = [shapely.make_valid(shape(f["geometry"])) for f in feats]
    data: dict[str, dict[str, Any]] = {}
    for level, (tol, min_area) in LEVELS.items():
        thin = shapely.coverage_simplify(geoms, tol)
        data[level] = {
            i: mapping(shapely.set_precision(_thin(g, min_area, i), PRECISION)) for i, g in zip(ids, thin, strict=True)
        }
    out.write_bytes(gzip.compress(json.dumps(data, separators=(",", ":")).encode(), mtime=0))
    return out


@cache
def _load() -> dict[str, dict[str, Any]]:
    from shapely.geometry import shape

    raw = json.loads(gzip.decompress(OUT.read_bytes()))
    return {level: {i: shape(g) for i, g in regions.items()} for level, regions in raw.items()}


def _clean(geom: Any, level: str) -> Any:
    """Closes the slivers between neighbours whose borders come from different sources, and drops pinholes."""
    import shapely
    from shapely.geometry import MultiPolygon, Polygon

    closed = shapely.make_valid(geom.buffer(CLOSE_DEG, join_style="mitre").buffer(-CLOSE_DEG, join_style="mitre"))
    polys = [
        Polygon(p.exterior, [h for h in p.interiors if Polygon(h).area >= SMALL_HOLE_DEG2[level]])
        for p in shapely.get_parts(closed)
        if isinstance(p, Polygon)
    ]
    return polys[0] if len(polys) == 1 else MultiPolygon(polys)


def _size(gj: dict[str, Any]) -> int:
    return len(json.dumps(gj, separators=(",", ":")))


@lru_cache(maxsize=256)
def _outline(ids: tuple[str, ...]) -> dict[str, Any] | None:
    import shapely
    from shapely.geometry import mapping

    level = "fine" if aliases.area_km2(list(ids)) <= FINE_MAX_KM2 else "coarse"
    shapes = _load()[level]
    geom = _clean(shapely.union_all([shapes[i] for i in ids]), level)
    for tol in (0.0, 0.1, 0.2, 0.4, 0.8):
        if tol:
            geom = shapely.make_valid(geom.simplify(tol, preserve_topology=True))
        gj = dict(mapping(shapely.set_precision(geom, PRECISION)))
        if _size(gj) <= MAX_BYTES:
            return gj
    return None


def outline(regions: list[str]) -> dict[str, Any] | None:
    """GeoJSON (Multi)Polygon of whole index regions (compact ids welcome); None for ALL or an empty scope."""
    if not regions or aliases.ALL in regions:
        return None
    return _outline(tuple(aliases.expand(regions)))
