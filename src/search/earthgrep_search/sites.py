"""Best cells -> sites: merge neighbouring cells, drop sites at the seed locations, rank.

- Cell centres come from the D6 cell ids (earthgrep.grid; vectorised here, checked against grid.unpack in tests).
- Distances are measured in CONUS Albers (EPSG:5070, metres), so cells in neighbouring UTM zones or states merge too.
- Two cells belong to one site when a chain of cells links them with centre distances <= merge_m (120 m = 3 cells at
  40 m, so gaps of up to two cells are bridged).
- A site is excluded when any of its cells lies within exclude_m of an `exclude` point (the seeds).
- similarity = the best cell's score; lon/lat = that cell's centre (always on the object, unlike a centroid);
  cell_count / area_m2 count only cells among the query's best `top_cells`, not the whole object on the ground.
"""

from functools import cache

import numpy as np
from pyproj import Transformer
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import KDTree

from earthgrep.grid import E0

ALBERS = 5070


def unpack_ids(ids: np.ndarray) -> dict[str, np.ndarray]:
    """Vectorised earthgrep.grid.unpack: hemisphere 1 | zone 6 | level 4 | row 24 | col 24 bits."""
    x = np.asarray(ids, dtype=np.uint64)
    col = (x & np.uint64((1 << 24) - 1)).astype(np.int64)
    row = ((x >> np.uint64(24)) & np.uint64((1 << 24) - 1)).astype(np.int64)
    level_m = 10 * 2 ** ((x >> np.uint64(48)) & np.uint64(15)).astype(np.int64)
    zone = ((x >> np.uint64(52)) & np.uint64(63)).astype(np.int64)
    south = ((x >> np.uint64(58)) & np.uint64(1)).astype(bool)
    return {"zone": zone, "south": south, "level_m": level_m, "row": row, "col": col}


@cache
def _to_lonlat(epsg: int) -> Transformer:
    return Transformer.from_crs(epsg, 4326, always_xy=True)


@cache
def _to_albers() -> Transformer:
    return Transformer.from_crs(4326, ALBERS, always_xy=True)


def cell_centres(ids: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(lon, lat, level_m) of each cell centre."""
    u = unpack_ids(ids)
    x = E0 + (u["col"] + 0.5) * u["level_m"]
    y = (u["row"] + 0.5) * u["level_m"]
    lon, lat = np.empty(len(x)), np.empty(len(x))
    epsg = np.where(u["south"], 32700, 32600) + u["zone"]
    for e in np.unique(epsg).tolist():
        sel = epsg == e
        lon[sel], lat[sel] = _to_lonlat(e).transform(x[sel], y[sel])
    return lon, lat, u["level_m"]


@cache
def _utm_to_albers(epsg: int) -> Transformer:
    return Transformer.from_crs(epsg, ALBERS, always_xy=True)


def cell_albers(ids: np.ndarray) -> np.ndarray:
    """[n, 2] cell centres in EPSG:5070 metres (one projection step, no lon/lat in between)."""
    u = unpack_ids(ids)
    x = E0 + (u["col"] + 0.5) * u["level_m"]
    y = (u["row"] + 0.5) * u["level_m"]
    out = np.empty((len(x), 2))
    epsg = np.where(u["south"], 32700, 32600) + u["zone"]
    for e in np.unique(epsg).tolist():
        sel = epsg == e
        out[sel, 0], out[sel, 1] = _utm_to_albers(e).transform(x[sel], y[sel])
    return out


def to_albers(lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
    x, y = _to_albers().transform(lon, lat)
    return np.column_stack([x, y])


def make_sites(
    scores: np.ndarray,
    ids: np.ndarray,
    regions: list[str],
    *,
    k_sites: int,
    merge_m: float,
    exclude: list[tuple[float, float]] | None = None,
    exclude_m: float = 200.0,
    layer: str = "l40-2024",
    best_cells: int = 0,
) -> list[dict]:
    """scores/ids/regions: the query's best cells (any order). Returns at most k_sites sites, best first.
    best_cells > 0 (v2): each site also gets "_best", the input indices of its best <= best_cells cells, best first."""
    if not len(scores):
        return []
    order = np.lexsort((ids, -scores))
    scores, ids = np.asarray(scores)[order], np.asarray(ids)[order]
    regions = [regions[i] for i in order]
    xy = cell_albers(ids)
    n = len(ids)
    if merge_m > 0 and n > 1:
        pairs = KDTree(xy).query_pairs(merge_m + 1e-6, output_type="ndarray")
        graph = coo_matrix((np.ones(len(pairs), np.int8), (pairs[:, 0], pairs[:, 1])), shape=(n, n))
        _, label = connected_components(graph, directed=False)
    else:
        label = np.arange(n)
    dropped = np.zeros(label.max() + 1, bool)
    if exclude:
        ex = to_albers(*np.asarray(exclude, dtype=float).T)
        near = KDTree(ex).query(xy, distance_upper_bound=exclude_m)[0] <= exclude_m
        dropped[np.unique(label[near])] = True
    # first occurrence of each label = its best cell (cells are sorted best first)
    labels, first = np.unique(label, return_index=True)
    keep = ~dropped[labels]
    labels, first = labels[keep], first[keep]
    ranked = np.argsort(first, kind="stable")[:k_sites]
    # lon/lat only for the cells of the returned sites
    member = np.flatnonzero(np.isin(label, labels[ranked]))
    lon, lat, level_m = np.zeros(n), np.zeros(n), np.zeros(n, np.int64)
    lon[member], lat[member], level_m[member] = cell_centres(ids[member])
    half_lat = level_m / 2 / 111_320.0
    half_lon = half_lat / np.cos(np.radians(lat))
    sites = []
    by_label = np.argsort(label[member], kind="stable")  # members grouped by site, best first within a site
    grouped = member[by_label]
    starts = np.searchsorted(label[grouped], labels[ranked], side="left")
    ends = np.searchsorted(label[grouped], labels[ranked], side="right")
    for i, b in enumerate(first[ranked].tolist()):
        m = grouped[starts[i] : ends[i]]  # the site's cells, best first
        sites.append(
            {
                "site_id": f"{layer}:{int(ids[b])}",
                "lon": round(float(lon[b]), 6),
                "lat": round(float(lat[b]), 6),
                "similarity": round(float(scores[b]), 6),
                "cell_count": len(m),
                "area_m2": float((level_m[m] ** 2).sum()),
                "region": regions[b],
                "bbox": [
                    round(float((lon[m] - half_lon[m]).min()), 6),
                    round(float((lat[m] - half_lat[m]).min()), 6),
                    round(float((lon[m] + half_lon[m]).max()), 6),
                    round(float((lat[m] + half_lat[m]).max()), 6),
                ],
            }
        )
        if best_cells:
            sites[-1]["_best"] = order[m[:best_cells]].tolist()
    return sites
