"""Access to the AlphaEarth Satellite Embedding COGs (moved here from experiments/first-tests/aef.py).

Data specs come from the dataset README
(gs://alphaearth_foundations/satellite_embedding/v1/annual/README.md, mirrored at
https://developers.google.com/earth-engine/guides/aef_on_gcs_readme):
  - 8192x8192 px tiles, 64 int8 channels A00..A63, -128 = masked (all channels).
  - de-quantise: ((v / 127.5) ** 2) * sign(v); de-quantised vectors have unit length.
  - internal overviews (4096, 2048, ... 1x1) are the MEAN of the child vectors, re-normalised to unit length,
    so reading overview k gives a valid 10 * 2**k m embedding layer (see earthgrep.levels).
Google's README says the bucket is requester-pays, yet its objects are readable anonymously over
https://storage.googleapis.com (measured 14 Oct 2026), which is the fast source from a GCP VM in us-central1.
The Source Cooperative mirror serves the identical files over plain HTTPS (no login, range reads only) and is the
default everywhere else.
"""

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import rasterio
import requests
from pyproj import Transformer
from rasterio.enums import Resampling
from rasterio.windows import Window

from earthgrep.levels import factor

if TYPE_CHECKING:  # geopandas is slow to import; annotations are lazy (PEP 649), so this costs nothing
    import geopandas as gpd

INDEX_URL = "https://data.source.coop/tge-labs/aef/v1/annual/aef_index.parquet"
# Google's own index: same 302,466 rows and tiles, but its `path` column holds gs:// URLs.
GCS_INDEX_URL = "https://storage.googleapis.com/alphaearth_foundations/satellite_embedding/v1/annual/aef_index.parquet"
INDEX_SOURCES = {"sourcecoop": (INDEX_URL, "aef_index.parquet"), "gcs": (GCS_INDEX_URL, "aef_index_gcs.parquet")}
# EARTHGREP_SOURCECOOP_BASE: where the mirror's files are fetched. The default goes through Source Cooperative's
# CDN; on AWS in us-west-2 the bucket itself is faster and free to read:
# https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop/ (path style: the bucket name has dots).
SOURCECOOP_BASE = os.environ.get("EARTHGREP_SOURCECOOP_BASE", "https://data.source.coop/")
HTTPS_PREFIXES = {
    "s3://us-west-2.opendata.source.coop/": SOURCECOOP_BASE,
    "gs://alphaearth_foundations/": "https://storage.googleapis.com/alphaearth_foundations/",
}
MASKED = -128
DIM = 64

# GDAL settings for cheap HTTPS range reads of COGs.
GDAL_ENV = dict(
    GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
    CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff",
    GDAL_HTTP_MULTIRANGE="YES",
    GDAL_HTTP_MERGE_CONSECUTIVE_RANGES="YES",
)


def load_index(cache_dir: Path, source: str = "sourcecoop") -> gpd.GeoDataFrame:
    """Tile index (302k rows: every tile x every year), a GeoParquet downloaded once (~70-78 MB) into cache_dir.
    source: "sourcecoop" (paths are s3:// of the mirror) or "gcs" (Google's index, paths are gs://)."""
    import geopandas as gpd

    url, name = INDEX_SOURCES[source]
    path = Path(cache_dir) / name
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        r = requests.get(url, timeout=300)
        r.raise_for_status()
        path.write_bytes(r.content)
    return gpd.read_parquet(path)


def s3_to_https(path: str) -> str:
    """Index stores s3://us-west-2.opendata.source.coop/tge-labs/aef/...; mirror it over HTTPS."""
    prefix = "s3://us-west-2.opendata.source.coop/"
    if not path.startswith(prefix):
        raise ValueError(f"unexpected tile path: {path}")
    return SOURCECOOP_BASE + path[len(prefix) :]


def tile_url(path: str) -> str:
    """HTTPS URL for an index path from either index (s3:// of the mirror or gs:// of Google's bucket)."""
    for prefix, https in HTTPS_PREFIXES.items():
        if path.startswith(prefix):
            return https + path[len(prefix) :]
    raise ValueError(f"unexpected tile path: {path}")


@dataclass
class Tile:
    url: str
    crs: str
    utm_zone: str
    year: int
    wgs84_bounds: tuple[float, float, float, float]


def find_tile(idx: gpd.GeoDataFrame, lat: float, lon: float, year: int) -> Tile:
    from shapely.geometry import Point

    hit = idx[(idx.year == year) & idx.intersects(Point(lon, lat))]
    if len(hit) == 0:
        raise ValueError(f"no {year} tile covers ({lat}, {lon})")
    if len(hit) > 1:  # UTM zones overlap at their edges; take the one whose centre is closest
        cx = (hit.wgs84_west + hit.wgs84_east) / 2
        hit = hit.iloc[[int(np.argmin(np.abs(cx.values - lon)))]]
    r = hit.iloc[0]
    return Tile(
        s3_to_https(r.path), r.crs, r.utm_zone, int(r.year), (r.wgs84_west, r.wgs84_south, r.wgs84_east, r.wgs84_north)
    )


def dequantise(arr: np.ndarray) -> np.ndarray:
    """int8 -> float32 per the dataset README. Masked values (-128) must be handled by the caller."""
    a = arr.astype(np.float32)
    return (a / 127.5) ** 2 * np.sign(a)


# float32 value of every int8 code, indexed by the code's uint8 view (code -1 -> 255, masked -128 -> 128). Built with
# dequantise itself, so a table lookup gives bit-identical values, about 5x faster on large arrays.
DECODE_LUT = dequantise(np.arange(256, dtype=np.uint8).view(np.int8))


def decode(vectors: np.ndarray) -> np.ndarray:
    """int8 [..., 64] -> float32 [..., 64] L2-normalised vectors: the one decoding of the MS2 vector space
    (docs/ms2/agent-contracts.md: de-quantise per the README, then normalise; similarity = dot product).
    Masked rows (-128) come out as zeros; callers that need validity check `vectors[..., 0] == MASKED`."""
    v = np.asarray(vectors, dtype=np.int8)
    if v.shape[-1] != DIM:
        raise ValueError(f"expected {DIM} channels last, got shape {v.shape}")
    f = DECODE_LUT[v.view(np.uint8)]
    f[v[..., 0] == MASKED] = 0
    n = np.sqrt(np.einsum("...i,...i->...", f, f))[..., None]
    return f / np.where(n > 0, n, 1).astype(np.float32)


def quantise(x: np.ndarray) -> np.ndarray:
    """float -> int8, the inverse of dequantise. OURS, not from the README: used to store layers we derive
    (e.g. re-pooled cells) in the same encoding as the source. -128 is never produced (reserved for masked)."""
    q = np.sign(x) * np.sqrt(np.abs(x)) * 127.5
    return np.clip(np.rint(q), -127, 127).astype(np.int8)


@dataclass
class RawLayer:
    """One tile at one level, as stored: int8 (64, H, W), -128 = masked."""

    data: np.ndarray
    transform: rasterio.Affine
    crs: str
    level_m: int
    seconds: float

    @property
    def mask(self) -> np.ndarray:
        return (self.data == MASKED).any(0)

    def unit_vectors(self) -> np.ndarray:
        """(H*W, 64) float32 unit vectors; masked rows are 0."""
        return unit_vectors(self.data)


def unit_vectors(data: np.ndarray) -> np.ndarray:
    mask = (data == MASKED).any(0).ravel()
    emb = dequantise(data).reshape(DIM, -1).T
    emb[mask] = 0
    n = np.linalg.norm(emb, axis=1, keepdims=True)
    return emb / np.where(n > 0, n, 1)


def read_level(url: str, level_m: int) -> RawLayer:
    """Read a whole tile at a level via its internal overview (l80 -> 1024x1024 cells).

    out_shape matching an overview size makes GDAL read that overview; nearest avoids any further resampling.
    """
    f = factor(level_m)
    t0 = time.time()
    with rasterio.Env(**GDAL_ENV), rasterio.open(url) as src:
        H, W = src.height // f, src.width // f
        arr = src.read(out_shape=(src.count, H, W), resampling=Resampling.nearest)
        tf = src.transform * src.transform.scale(src.width / W, src.height / H)
        crs = src.crs.to_string()
    return RawLayer(arr, tf, crs, level_m, time.time() - t0)


def read_window(url: str, lat: float, lon: float, half: int = 16) -> RawLayer:
    """Range-read a (2*half)^2 window at native 10 m around a point.

    Measured 24 Sep 2026: blocks are 1024x1024 px, zstd, band-interleaved, so one small window still costs
    64 block reads (~15 s over HTTPS). Native reads only pay off for many pixels at once, never per point.
    """
    t0 = time.time()
    with rasterio.Env(**GDAL_ENV), rasterio.open(url) as src:
        x, y = Transformer.from_crs("EPSG:4326", src.crs, always_xy=True).transform(lon, lat)
        r, c = src.index(x, y)
        # ty 0.0.85 does not see rasterio's Window(col_off, row_off, width, height) constructor.
        win = Window(c - half, r - half, 2 * half, 2 * half)  # ty: ignore[too-many-positional-arguments]
        arr = src.read(window=win)
        tf = src.window_transform(win)
        crs = src.crs.to_string()
    return RawLayer(arr, tf, crs, 10, time.time() - t0)
