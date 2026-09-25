"""Object-level ranking helpers shared by the OSM tests (same rules as experiments/first-tests/test5_seed_objects.py)."""
import numpy as np
from scipy import ndimage

CELL_M = 80
OBJ_LEVEL_DROP, CLOSE_M, PAD_M, BOX_KM = 0.05, 500, 1000, 10
CLOSE_C, PAD_C, BOX_C = CLOSE_M / CELL_M, int(PAD_M / CELL_M) + 1, int(BOX_KM * 1000 / CELL_M)
HA = CELL_M ** 2 / 1e4


def disc(radius_cells):
    r = int(np.ceil(radius_cells)); y, x = np.ogrid[-r:r + 1, -r:r + 1]
    return (x * x + y * y) <= radius_cells ** 2


def grow_object(mask, r, c, close_cells=CLOSE_C, box_cells=BOX_C):
    """Connected object containing (r,c) in a boolean grid after bridging gaps of `close_cells`.
    Returns (cells: bool window of UNdilated mask cells, (r0, c0) window offset)."""
    H, W = mask.shape
    r0, r1 = max(r - box_cells, 0), min(r + box_cells + 1, H)
    c0, c1 = max(c - box_cells, 0), min(c + box_cells + 1, W)
    win = mask[r0:r1, c0:c1]
    assert win[r - r0, c - c0]
    dil = ndimage.binary_dilation(win, structure=disc(close_cells))
    lab, _ = ndimage.label(dil, structure=np.ones((3, 3)))
    return win & (lab == lab[r - r0, c - c0]), (r0, c0)


def paint_padded(target, cells, off, value, pad_cells=PAD_C):
    r0, c0 = off; h, w = cells.shape; H, W = target.shape
    R0, C0 = max(r0 - pad_cells, 0), max(c0 - pad_cells, 0)
    R1, C1 = min(r0 + h + pad_cells, H), min(c0 + w + pad_cells, W)
    big = np.zeros((R1 - R0, C1 - C0), bool)
    big[r0 - R0:r0 - R0 + h, c0 - C0:c0 - C0 + w] = cells
    big = ndimage.binary_dilation(big, structure=disc(pad_cells))
    target[R0:R1, C0:C1][big] = value


def pad_mask(mask, pad_cells=PAD_C):
    return ndimage.binary_dilation(mask, structure=disc(pad_cells)) if mask.any() else mask


def iter_objects(grid, n):
    """Greedy object ranking on a (H,W) float grid (−inf = unavailable). Yields dicts with rows/cols arrays.
    Mutates `grid` (removes each object + pad)."""
    W = grid.shape[1]
    for _ in range(n):
        k = int(grid.argmax()); v = float(grid.flat[k])
        if not np.isfinite(v):
            return
        r, c = divmod(k, W)
        cells, off = grow_object(grid >= v - OBJ_LEVEL_DROP, r, c)
        rr, cc = np.nonzero(cells)
        yield dict(max=v, r=r, c=c, rows=rr + off[0], cols=cc + off[1])
        paint_padded(grid, cells, off, -np.inf)


def haversine_km(lat1, lon1, lat2, lon2):
    p = np.pi / 180
    a = np.sin((lat2 - lat1) * p / 2) ** 2 + np.cos(lat1 * p) * np.cos(lat2 * p) * np.sin((lon2 - lon1) * p / 2) ** 2
    return 2 * 6371 * np.arcsin(np.sqrt(a))


def rasterize_geoms(geoms_wgs84, layer):
    """Boolean (H,W) mask of cells whose centre falls inside any of the WGS84 geometries, on the layer grid."""
    from rasterio.features import rasterize
    import geopandas as gpd
    if len(geoms_wgs84) == 0:
        return np.zeros((layer.H, layer.W), bool)
    g = gpd.GeoSeries(list(geoms_wgs84), crs="EPSG:4326").to_crs(layer.crs)
    g = [x for x in g if x is not None and not x.is_empty]
    if not g:
        return np.zeros((layer.H, layer.W), bool)
    return rasterize([(x, 1) for x in g], out_shape=(layer.H, layer.W), transform=layer.transform, fill=0, dtype="uint8").astype(bool)
