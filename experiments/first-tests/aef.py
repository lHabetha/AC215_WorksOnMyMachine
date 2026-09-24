"""Small helpers for the AlphaEarth Satellite Embedding COGs (feasibility tests only).

Data specs come from the dataset README
(gs://alphaearth_foundations/satellite_embedding/v1/annual/README.md, mirrored at
https://developers.google.com/earth-engine/guides/aef_on_gcs_readme):
  - 8192x8192 px tiles, 64 int8 channels A00..A63, -128 = masked (all channels).
  - de-quantise: ((v / 127.5) ** 2) * sign(v); de-quantised vectors have unit length.
  - internal overviews (4096, 2048, ... 1x1) are the MEAN of the child vectors,
    re-normalised to unit length, so reading overview level k gives a valid
    10 * 2**k m embedding layer for free.
Google's bucket is requester-pays; we read the identical files from the
Source Cooperative mirror over plain HTTPS (no login, range reads only).
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
import requests
from pyproj import Transformer
from rasterio.enums import Resampling
from rasterio.windows import Window
from shapely.geometry import Point

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
OUT = HERE / "out"
INDEX_URL = "https://data.source.coop/tge-labs/aef/v1/annual/aef_index.parquet"
INDEX_PATH = DATA / "aef_index.parquet"
MASKED = -128
ATTRIBUTION = ("The AlphaEarth Foundations Satellite Embedding dataset is produced "
               "by Google and Google DeepMind. CC-BY 4.0.")

# GDAL settings for cheap HTTPS range reads of COGs.
GDAL_ENV = dict(
    GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
    CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff",
    GDAL_HTTP_MULTIRANGE="YES",
    GDAL_HTTP_MERGE_CONSECUTIVE_RANGES="YES",
)


def load_index() -> gpd.GeoDataFrame:
    """Tile index (302k rows: every tile x every year). Downloaded once (~78 MB)."""
    DATA.mkdir(exist_ok=True)
    if not INDEX_PATH.exists():
        print(f"downloading tile index -> {INDEX_PATH}")
        r = requests.get(INDEX_URL, timeout=300)
        r.raise_for_status()
        INDEX_PATH.write_bytes(r.content)
    return gpd.read_parquet(INDEX_PATH)


def s3_to_https(path: str) -> str:
    """Index stores s3://us-west-2.opendata.source.coop/tge-labs/aef/...; mirror it over HTTPS."""
    prefix = "s3://us-west-2.opendata.source.coop/"
    assert path.startswith(prefix), path
    return "https://data.source.coop/" + path[len(prefix):]


@dataclass
class Tile:
    url: str
    crs: str
    utm_zone: str
    year: int
    wgs84_bounds: tuple[float, float, float, float]


def find_tile(idx: gpd.GeoDataFrame, lat: float, lon: float, year: int) -> Tile:
    hit = idx[(idx.year == year) & idx.intersects(Point(lon, lat))]
    if len(hit) == 0:
        raise ValueError(f"no {year} tile covers ({lat}, {lon})")
    if len(hit) > 1:  # UTM zones overlap at their edges; take the one whose centre is closest
        cx = (hit.wgs84_west + hit.wgs84_east) / 2
        hit = hit.iloc[[int(np.argmin(np.abs(cx.values - lon)))]]
    r = hit.iloc[0]
    return Tile(s3_to_https(r.path), r.crs, r.utm_zone, int(r.year),
                (r.wgs84_west, r.wgs84_south, r.wgs84_east, r.wgs84_north))


def dequantise(arr: np.ndarray) -> np.ndarray:
    a = arr.astype(np.float32)
    return (a / 127.5) ** 2 * np.sign(a)


@dataclass
class Layer:
    emb: np.ndarray        # (H*W, 64) float32 unit vectors, masked rows are 0
    mask: np.ndarray       # (H, W) bool, True = masked
    H: int
    W: int
    transform: rasterio.Affine
    crs: str
    tile: Tile
    seconds: float

    def rc(self, lat: float, lon: float) -> tuple[int, int]:
        x, y = Transformer.from_crs("EPSG:4326", self.crs, always_xy=True).transform(lon, lat)
        c, r = (~self.transform) * (x, y)
        return int(r), int(c)

    def latlon(self, r: float, c: float) -> tuple[float, float]:
        x, y = self.transform * (c + 0.5, r + 0.5)
        lon, lat = Transformer.from_crs(self.crs, "EPSG:4326", always_xy=True).transform(x, y)
        return lat, lon

    def vec(self, lat: float, lon: float) -> np.ndarray:
        r, c = self.rc(lat, lon)
        return self.emb[r * self.W + c]

    @property
    def pixel_m(self) -> float:
        return abs(self.transform.a)


def read_overview(tile: Tile, factor: int = 8) -> Layer:
    """Read the whole tile at 1/factor via the internal overview (factor 8 -> 1024x1024 cells of 80 m)."""
    t0 = time.time()
    with rasterio.Env(**GDAL_ENV), rasterio.open(tile.url) as src:
        H, W = src.height // factor, src.width // factor
        arr = src.read(out_shape=(src.count, H, W), resampling=Resampling.nearest)
        tf = src.transform * src.transform.scale(src.width / W, src.height / H)
        crs = src.crs.to_string()
    mask = (arr == MASKED).any(0)
    emb = dequantise(arr).reshape(64, -1).T
    emb[mask.ravel()] = 0
    n = np.linalg.norm(emb, axis=1, keepdims=True)
    emb = emb / np.where(n > 0, n, 1)
    return Layer(emb, mask, H, W, tf, crs, tile, time.time() - t0)


def read_window(tile: Tile, lat: float, lon: float, half: int = 16) -> tuple[np.ndarray, float]:
    """Range-read a (2*half)^2 window at native 10 m around a point. Returns ((n,64) unit vectors, seconds).

    Measured 24 Sep 2026: blocks are 1024x1024 px, zstd, band-interleaved, so one window inside a single
    block still costs 64 block reads (~15 s over HTTPS); a whole 1/8 overview costs ~4-7 s. Native 10 m
    reads are only worth it for many pixels at once (ingest), never per point."""
    t0 = time.time()
    with rasterio.Env(**GDAL_ENV), rasterio.open(tile.url) as src:
        x, y = Transformer.from_crs("EPSG:4326", src.crs, always_xy=True).transform(lon, lat)
        r, c = src.index(x, y)
        win = Window(c - half, r - half, 2 * half, 2 * half)
        arr = src.read(window=win)
    mask = (arr == MASKED).any(0)
    emb = dequantise(arr).reshape(64, -1).T[~mask.ravel()]
    emb /= np.linalg.norm(emb, axis=1, keepdims=True) + 1e-9
    return emb, time.time() - t0


def components(sims: np.ndarray, thresh: float, min_cells: int = 1) -> list[dict]:
    """Threshold -> 8-connected components -> ranked by max similarity (so one big farm is one hit)."""
    from scipy import ndimage
    lab, n = ndimage.label(sims >= thresh, structure=np.ones((3, 3)))
    if n == 0:
        return []
    ids = np.arange(1, n + 1)
    sizes = ndimage.sum(np.ones_like(sims), lab, ids)
    maxs = ndimage.maximum(sims, lab, ids)
    means = ndimage.mean(sims, lab, ids)
    cents = ndimage.center_of_mass(np.ones_like(sims), lab, ids)
    comps = [dict(id=int(i), cells=int(s), maxsim=float(mx), meansim=float(me), r=float(cr), c=float(cc))
             for i, s, mx, me, (cr, cc) in zip(ids, sizes, maxs, means, cents) if s >= min_cells]
    comps.sort(key=lambda d: -d["maxsim"])
    return comps


def satellite_map(center: tuple[float, float], zoom: int = 9):
    import folium
    m = folium.Map(center, zoom_start=zoom, tiles=None)
    folium.TileLayer(
        "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Esri World Imagery", name="satellite").add_to(m)
    folium.TileLayer("OpenStreetMap", name="osm").add_to(m)
    return m


# ----------------------------------------------------------------------------
# Verification helpers: links, chips, heatmaps. Everything a human needs to
# check a result against Google Maps / Google Earth.
# ----------------------------------------------------------------------------

def gmaps_link(lat: float, lon: float, alt_m: int = 3000) -> str:
    """Google Maps, satellite layer, pin on the point."""
    return f"https://www.google.com/maps/place/{lat:.5f},{lon:.5f}/@{lat:.5f},{lon:.5f},{alt_m}m/data=!3m1!1e3"


def gearth_link(lat: float, lon: float, alt_m: int = 3000) -> str:
    return f"https://earth.google.com/web/@{lat:.5f},{lon:.5f},0a,{alt_m}d,35y,0h,0t,0r"


def esri_chip_url(lat: float, lon: float, half_km: float = 1.5, size: int = 400) -> str:
    """Static satellite image (Esri World Imagery, no key needed) centred on the point."""
    dlat = half_km / 111.0
    dlon = half_km / (111.0 * np.cos(np.radians(lat)))
    bbox = f"{lon-dlon},{lat-dlat},{lon+dlon},{lat+dlat}"
    return ("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export"
            f"?bbox={bbox}&bboxSR=4326&imageSR=4326&size={size},{size}&format=png&f=image")


def popup_html(title: str, lat: float, lon: float, extra: str = "") -> str:
    return (f"<b>{title}</b><br>{extra}<br>lat, lon = <code>{lat:.5f}, {lon:.5f}</code><br>"
            f"<a href='{gmaps_link(lat, lon)}' target='_blank'>Google Maps (satellite)</a> · "
            f"<a href='{gearth_link(lat, lon)}' target='_blank'>Google Earth</a>")


def heatmap_overlay(sims: np.ndarray, layer: "Layer", path: Path, tiers=((0.9, (220, 0, 0)), (0.85, (255, 120, 0)),
                                                                        (0.8, (255, 220, 0)), (0.75, (255, 255, 160)))):
    """Reproject a similarity grid to WGS84 and write a transparent PNG with discrete colour tiers.
    Returns (png_path, folium bounds [[south, west], [north, east]]).
    Cells below the lowest tier and masked cells are transparent."""
    from PIL import Image
    from rasterio.warp import calculate_default_transform, reproject, Resampling as R
    from rasterio.crs import CRS
    src_crs = CRS.from_string(layer.crs)
    dst_crs = CRS.from_epsg(4326)
    dst_tf, W, H = calculate_default_transform(src_crs, dst_crs, layer.W, layer.H, *_bounds(layer))
    out = np.full((H, W), -1, np.float32)
    reproject(sims.astype(np.float32), out, src_transform=layer.transform, src_crs=src_crs,
              dst_transform=dst_tf, dst_crs=dst_crs, src_nodata=-1, dst_nodata=-1, resampling=R.nearest)
    rgba = np.zeros((H, W, 4), np.uint8)
    for th, col in sorted(tiers, key=lambda t: t[0]):
        sel = out >= th
        rgba[sel, :3] = col
        rgba[sel, 3] = 190
    Image.fromarray(rgba, "RGBA").save(path)
    west, north = dst_tf * (0, 0)
    east, south = dst_tf * (W, H)
    return path, [[south, west], [north, east]]


def _bounds(layer: "Layer"):
    return rasterio.transform.array_bounds(layer.H, layer.W, layer.transform)


def add_heatmap(m, sims: np.ndarray, layer: "Layer", path: Path, name: str):
    import folium
    png, bounds = heatmap_overlay(sims, layer, path)
    folium.raster_layers.ImageOverlay(str(png), bounds=bounds, opacity=0.75, name=name, interactive=False).add_to(m)
    return png, bounds


def add_legend(m):
    import folium
    html = """<div style="position:fixed;bottom:30px;left:30px;z-index:9999;background:white;padding:8px 10px;
    border:1px solid #888;font:13px sans-serif">
    <b>cosine similarity to query</b><br>
    <span style="background:rgb(220,0,0);padding:0 8px">&nbsp;</span> ≥ 0.90<br>
    <span style="background:rgb(255,120,0);padding:0 8px">&nbsp;</span> 0.85 – 0.90<br>
    <span style="background:rgb(255,220,0);padding:0 8px">&nbsp;</span> 0.80 – 0.85<br>
    <span style="background:rgb(255,255,160);padding:0 8px">&nbsp;</span> 0.75 – 0.80<br>
    red circles = ranked components (click for coordinates + Google Maps link)<br>
    click anywhere on the map to read lat/lon
    </div>"""
    m.get_root().html.add_child(folium.Element(html))
    folium.LatLngPopup().add_to(m)
