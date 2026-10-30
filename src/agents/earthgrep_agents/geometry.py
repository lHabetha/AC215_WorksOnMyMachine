"""Small flat-earth geometry helpers shared by the MS2 harness and the v2 tools (moved out of harness.py, 29 Oct).

Good to a few metres at the scale of one place (a few km); never used for areas or long distances."""

import math

# Search merges best cells closer than merge_m into one site. 120 m (3 cells at 40 m) is the search service's default;
# for large objects a third of their typical size, so the fragments of one airport become one site.
MERGE_MIN_M, MERGE_MAX_M = 120.0, 1000.0


def metres(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Distance in metres between two lon/lat points (equirectangular)."""
    dx = (lon2 - lon1) * 111_320 * math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot(dx, (lat2 - lat1) * 110_540)


def in_ring(lon: float, lat: float, ring: list) -> bool:
    """Point in one closed or open lon/lat ring (even-odd rule)."""
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1], strict=True):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def in_geometry(lon: float, lat: float, geom: dict | None) -> bool:
    """Point in a GeoJSON Polygon/MultiPolygon (outer rings minus holes)."""
    if not geom:
        return False
    polys = [geom.get("coordinates") or []] if geom.get("type") == "Polygon" else geom.get("coordinates") or []
    for rings in polys:
        if rings and in_ring(lon, lat, rings[0]) and not any(in_ring(lon, lat, h) for h in rings[1:]):
            return True
    return False


def merge_distance(typical_m: float | None) -> float:
    """merge_m for /v1/search: a third of the object's typical size, clamped to 120-1,000 m (120 m when unknown)."""
    if not typical_m:
        return MERGE_MIN_M
    return float(min(max(typical_m / 3, MERGE_MIN_M), MERGE_MAX_M))
