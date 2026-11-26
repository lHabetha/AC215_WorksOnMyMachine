"""Scope polygons (v2 P24): union, intersect, minus and buffer of parts, clipped to the index, measured.

Pure geometry on shapely objects in WGS84 lon/lat, no database: earthgrep_tools.scope_osm fetches the parts and
set_polygon (P31) calls finish() before storing the mask with POST /v1/scopes.

- Buffers are in metres, done in an azimuthal equidistant projection centred on the part (true distances near the
  centre; within ~1 % up to ~1,000 km away, which covers a state or a small country). A part wider than that is
  buffered region by region (split along the index regions it touches), so "within 5 km of the US coast" stays right.
- Lines and points only count after a buffer ("within 5 km of the coast"); without one they have no area.
- coverage = share of the polygon's area inside the index's 581 regions (the shoreline-clipped outlines of
  states.py), so coastal and marine scopes say how little of them we can search.
- Cells are estimated from the clipped area (1,600 m² per 40 m cell); the search service counts the exact cells when
  the mask is stored.
"""

from dataclasses import dataclass
from typing import Any, Literal

from earthgrep_tools.states import _tree

Combine = Literal["union", "intersect", "minus"]
CELL_M2 = {40: 1600.0, 320: 102_400.0}
LOCAL_BUFFER_KM = 1000.0  # parts wider than this are buffered region by region
MAX_VERTICES = 20_000  # stored masks are simplified to at most this many vertices
MIN_PART_CELLS = 4  # parts and holes smaller than this many cells are dropped from a mask
SIMPLIFY_DEG = (0.0002, 0.0005, 0.001, 0.002, 0.005, 0.01)  # ~20 m .. ~1 km, tried in order


@dataclass
class Finished:
    geometry: Any  # shapely (Multi)Polygon, WGS84, clipped to the index
    area_km2: float  # of the clipped polygon
    full_area_km2: float  # before clipping
    coverage: float  # clipped / full
    regions: list[str]  # index regions it touches
    vertices: int
    simplified_deg: float  # tolerance used to stay under MAX_VERTICES (0 = none)
    parts: int = 1  # polygons in the mask
    dropped_parts: int = 0  # slivers smaller than MIN_PART_CELLS cells, left out
    dropped_km2: float = 0.0

    def cells(self, resolution_m: int) -> int:
        return round(self.area_km2 * 1e6 / CELL_M2[int(resolution_m)])

    def geojson(self) -> dict[str, Any]:
        from shapely.geometry import mapping

        return dict(mapping(self.geometry))


def geodesic_area_km2(geom: Any) -> float:
    from pyproj import Geod

    if geom.is_empty:
        return 0.0
    area, _ = Geod(ellps="WGS84").geometry_area_perimeter(geom)
    return abs(area) / 1e6


def _width_km(geom: Any) -> float:
    from pyproj import Geod

    w, s, e, n = geom.bounds
    return max(Geod(ellps="WGS84").inv(w, s, e, n)[2], Geod(ellps="WGS84").inv(w, n, e, s)[2]) / 1000


def _local_buffer(geom: Any, metres: float) -> Any:
    import numpy as np
    import shapely
    from pyproj import CRS, Transformer

    c = geom.centroid
    aeqd = CRS.from_proj4(f"+proj=aeqd +lat_0={c.y} +lon_0={c.x} +datum=WGS84 +units=m")
    fwd = Transformer.from_crs(4326, aeqd, always_xy=True)
    back = Transformer.from_crs(aeqd, 4326, always_xy=True)

    def via(t: Transformer) -> Any:
        return lambda xy: np.column_stack(t.transform(xy[:, 0], xy[:, 1]))

    return shapely.transform(shapely.transform(geom, via(fwd)).buffer(metres, quad_segs=8), via(back))


def buffer_m(geom: Any, metres: float) -> Any:
    """Grow (metres > 0) or shrink (< 0) a geometry by a distance in metres; lines and points become areas."""
    import shapely

    if geom.is_empty or metres == 0:
        return geom
    if _width_km(geom) <= LOCAL_BUFFER_KM:
        return shapely.make_valid(_local_buffer(geom, metres))
    pieces = []
    tree, _ = index_tree()
    for i in tree.query(geom, predicate="intersects"):
        piece = geom.intersection(_region_geoms()[int(i)].buffer(0.5))  # ~50 km margin, so pieces overlap
        if not piece.is_empty:
            pieces.append(_local_buffer(piece, metres))
    if not pieces:  # nowhere near the index: one projection is good enough
        return shapely.make_valid(_local_buffer(geom, metres))
    return shapely.make_valid(shapely.union_all(pieces))


def area_only(geom: Any) -> Any:
    """The polygonal part of a geometry (lines and points dropped)."""
    import shapely
    from shapely.geometry import MultiPolygon, Polygon

    if isinstance(geom, Polygon | MultiPolygon):
        return geom
    polys = [g for g in shapely.get_parts(geom) if isinstance(g, Polygon | MultiPolygon)]
    return shapely.union_all(polys) if polys else Polygon()


def combine(parts: list[Any], how: Combine = "union", buffer: float | None = None) -> Any:
    """Combine part geometries: union of all, intersection of all, or the first minus the rest; then buffer.

    A part that is only lines or points (a coastline, airports) needs a buffer to have an area: with `buffer` set,
    such parts are buffered before combining, and the buffer is not applied again afterwards to the result.
    """
    import shapely
    from shapely.geometry import Polygon

    if not parts:
        return Polygon()
    linear = [area_only(p).is_empty for p in parts]
    if buffer and any(linear):
        parts = [buffer_m(p, buffer) if lin else p for p, lin in zip(parts, linear, strict=True)]
        buffer = None
    parts = [shapely.make_valid(area_only(p)) for p in parts]
    if how == "union":
        out = shapely.union_all(parts)
    elif how == "intersect":
        out = parts[0]
        for p in parts[1:]:
            out = out.intersection(p)
    else:
        out = parts[0].difference(shapely.union_all(parts[1:])) if len(parts) > 1 else parts[0]
    out = area_only(out)
    return area_only(buffer_m(out, buffer)) if buffer else out


def _region_geoms() -> Any:
    return index_tree()[0].geometries  # type: ignore[attr-defined]


def index_tree() -> tuple[Any, list[str]]:
    """STRtree over the 581 index region outlines and their ids (shared with states.region_of)."""
    tree, ids = _tree()
    return tree, ids


def clip_to_index(geom: Any) -> tuple[Any, list[str]]:
    """The part of `geom` inside the index regions, and the regions it touches."""
    import shapely

    tree, ids = index_tree()
    hits = sorted(int(i) for i in tree.query(geom, predicate="intersects"))
    if not hits:
        return shapely.Polygon(), []
    inside = [geom.intersection(_region_geoms()[i]) for i in hits]
    keep = [(i, g) for i, g in zip(hits, inside, strict=True) if not area_only(g).is_empty and g.area > 0]
    return area_only(shapely.union_all([g for _, g in keep])), sorted(ids[i] for i, _ in keep)


def _vertices(geom: Any) -> int:
    import shapely

    return int(shapely.get_num_coordinates(geom))


def lean(geom: Any, resolution_m: int) -> tuple[Any, int, float]:
    """A lean mask for the search service: each part simplified to half a cell, parts and holes smaller than
    MIN_PART_CELLS cells dropped (they hold no whole cell). Returns the geometry, dropped parts and their km²."""
    import shapely
    from shapely.geometry import Polygon

    min_km2 = MIN_PART_CELLS * CELL_M2[int(resolution_m)] / 1e6
    tol = int(resolution_m) / 2 / 111_320  # half a cell, in degrees (at most half a cell off anywhere)
    keep, dropped, lost = [], 0, 0.0
    for part in shapely.get_parts(area_only(geom)):
        if part.is_empty:
            continue
        km2 = geodesic_area_km2(part)
        if km2 < min_km2:
            dropped, lost = dropped + 1, lost + km2
            continue
        holes = [h for h in part.interiors if geodesic_area_km2(Polygon(h)) >= min_km2]
        part = Polygon(part.exterior, holes).simplify(tol, preserve_topology=True)
        keep.append(shapely.make_valid(part))
    return area_only(shapely.union_all(keep)) if keep else Polygon(), dropped, round(lost, 4)


def finish(geom: Any, resolution_m: int | None = None) -> Finished:
    """Clip to the index, make it lean (with a resolution), simplify for storage, measure: what set_polygon reports
    and stores."""
    import shapely

    geom = shapely.make_valid(area_only(geom))
    full = geodesic_area_km2(geom)
    clipped, regions = clip_to_index(geom)
    dropped, lost = 0, 0.0
    if resolution_m is not None:
        clipped, dropped, lost = lean(clipped, resolution_m)
    tol = 0.0
    for t in SIMPLIFY_DEG:
        if _vertices(clipped) <= MAX_VERTICES:
            break
        tol = t
        clipped = area_only(shapely.make_valid(clipped.simplify(t, preserve_topology=True)))
    area = geodesic_area_km2(clipped)
    cov = min(1.0, area / full) if full > 0 else 0.0
    n = len(shapely.get_parts(clipped))
    return Finished(
        clipped, round(area, 3), round(full, 3), round(cov, 4), regions, _vertices(clipped), tol, n, dropped, lost
    )
