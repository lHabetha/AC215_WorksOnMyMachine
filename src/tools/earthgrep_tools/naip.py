"""Direct NAIP reads (EARTHGREP_IMAGERY_BACKEND=direct, the default): footprint index + windowed COG reads.

Why: the Planetary Computer data API (backend `pc_tiler`, imagery.py) blocks an IP with 403 "You have exceeded a rate
limit" after ~85 requests in ~90 s, for minutes (docs/ms2/agent.md). The NAIP COGs themselves sit in a public Azure
blob container (`naipeuwest/naip`, West Europe), and blob reads have no such per-request limit. Measurements and the
before/after comparison: docs/ms2/imagery.md.

1. **Footprint index.** The newest NAIP item per state + quarter quad since `naip_since`, built once from Planetary
   Computer's GeoParquet snapshot of the collection's STAC items (`build_index`, `python -m earthgrep_tools
   build-naip-index`), stored at `naip_index_uri` (gs://earthgrep-dev-layers/imagery/naip-index/, ~9 MB, ~220k items)
   and held in memory: a chip's items are a numpy bbox comparison, no STAC or mosaic request.
2. **Access.** Anonymous HTTPS range reads (GDAL /vsicurl/). If the container ever refuses anonymous reads (403/409),
   a SAS token from the Planetary Computer token endpoint is used instead: one request per ~hour for all workers
   (cached in Redis until 10 minutes before it expires). Tokens never leave the worker (PC terms: not transferable).
3. **Window.** The chip square (Web Mercator, as before) is mapped into the item's UTM grid and read from the overview
   whose pixels are just finer than the output pixels (a 2 km chip at 512 px reads the x4 or x8 overview: ~0.5-1 MB
   instead of ~40 MB at native resolution). Then it is reprojected to the px x px Mercator grid (bilinear).
4. **Mosaic.** A chip that runs off its item (quarter quads are ~6 x 7 km) is filled from the other items under it
   (at most 4), same campaign year first, then newest; all-black pixels count as no data.
"""

import math
import re
import tempfile
import threading
import time
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from earthgrep.runlog import get_logger

log = get_logger("tools")

FULL = 0.995  # coverage that counts as a full chip (same as imagery.py)
MAX_ITEMS = 4  # items read for one chip at most
MAX_FACTOR = 32  # NAIP COGs have overviews x2 ... x32
# GDAL settings for COG range reads over HTTPS. One request for the header (IFDs + tile offsets of every level fit in
# 64 KB), merged ranges for neighbouring tiles, no directory listing (which would be an extra request per file).
GDAL_ENV = {
    "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
    "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tif",
    "GDAL_HTTP_MERGE_CONSECUTIVE_RANGES": "YES",
    "GDAL_HTTP_MULTIPLEX": "YES",
    "GDAL_INGESTED_BYTES_AT_OPEN": "65536",
    "GDAL_HTTP_MAX_RETRY": "3",
    "GDAL_HTTP_RETRY_DELAY": "1",
    "VSI_CACHE": "TRUE",
}
_AUTH = re.compile(r"\b(401|403|409)\b|AuthenticationFailed|PublicAccessNotPermitted|AuthorizationFailure", re.I)
# NAIP item id: <st>_m_<quad 7 digits>_<quarter>_<utm>_<gsd cm>_<acquired>[_<processed>]
_QQ = re.compile(r"^([a-z]{2})_m_(\d{7})_([a-z]{2})_")


class NaipAuthError(RuntimeError):
    """The blob store refused the read (anonymous access off, or the SAS token expired)."""


# ---- footprint index ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class NaipItem:
    id: str
    href: str  # https URL of the COG, or a local path (tests)
    bbox: tuple[float, float, float, float]  # WGS84 west, south, east, north
    captured: date
    epsg: int
    res: float  # native pixel size in m (0.3 / 0.6 / 1.0)


def qq_key(item_id: str) -> str:
    """'ma_m_4207148_nw_19_030_20230707_20231116' -> 'ma_4207148_nw' (state + quarter quad, the same every campaign).
    Quarter quads on a state line are flown by both states, so they keep one item per state."""
    m = _QQ.match(item_id)
    return f"{m[1]}_{m[2]}_{m[3]}" if m else item_id


def build_index(tables: Iterable[Any], since: date) -> Any:
    """Newest item per qq_key acquired on or after `since`, from stac-geoparquet tables of the `naip` collection
    (columns id, bbox, datetime, proj:epsg, proj:transform, assets). Returns a pyarrow table with the columns
    id, href, xmin, ymin, xmax, ymax, captured, epsg, res."""
    import pyarrow as pa
    import pyarrow.compute as pyarrow_compute

    pc: Any = pyarrow_compute  # its functions are generated at import time, so type checkers cannot see them
    parts = []
    for t in tables:
        bbox = t["bbox"]
        parts.append(
            pa.table(
                {
                    "id": t["id"],
                    "href": pc.struct_field(pc.struct_field(t["assets"], "image"), "href"),
                    "xmin": pc.struct_field(bbox, "xmin"),
                    "ymin": pc.struct_field(bbox, "ymin"),
                    "xmax": pc.struct_field(bbox, "xmax"),
                    "ymax": pc.struct_field(bbox, "ymax"),
                    "captured": pc.cast(t["datetime"], pa.date32()),
                    "epsg": pc.cast(t["proj:epsg"], pa.int32()),
                    "res": pc.list_element(t["proj:transform"], 0),
                }
            )
        )
    t = pa.concat_tables(parts)
    t = t.filter(pc.greater_equal(t["captured"], pa.scalar(since, pa.date32())))
    t = t.append_column("qq", pa.array([qq_key(i) for i in t["id"].to_pylist()], pa.string()))
    t = t.sort_by([("qq", "ascending"), ("captured", "descending"), ("id", "descending")])
    qq = np.asarray(t["qq"].to_pylist(), dtype=object)
    first = np.ones(len(qq), bool)
    first[1:] = qq[1:] != qq[:-1]
    return t.filter(pa.array(first)).drop_columns(["qq"]).sort_by([("id", "ascending")])


class NaipIndex:
    """The footprint index in memory: bbox arrays for the lookup, the table for the few rows a chip needs."""

    def __init__(self, table: Any, name: str = "naip-index") -> None:
        self.table = table
        self.name = name
        self._b = np.column_stack([table[c].to_numpy() for c in ("xmin", "ymin", "xmax", "ymax")]).astype(np.float64)

    def __len__(self) -> int:
        return len(self._b)

    @classmethod
    def read(cls, path: Path) -> NaipIndex:
        import pyarrow.parquet as pq

        return cls(pq.read_table(path), name=path.name)

    def lookup(self, bbox: Sequence[float]) -> list[NaipItem]:
        """Items whose bbox intersects `bbox` (west, south, east, north), newest first."""
        w, s, e, n = bbox
        b = self._b
        hit = np.flatnonzero((b[:, 0] < e) & (b[:, 2] > w) & (b[:, 1] < n) & (b[:, 3] > s))
        items = [
            NaipItem(
                id=r["id"],
                href=r["href"],
                bbox=(r["xmin"], r["ymin"], r["xmax"], r["ymax"]),
                captured=r["captured"],
                epsg=int(r["epsg"]),
                res=float(r["res"]),
            )
            for r in self.table.take(hit).to_pylist()
        ]
        items.sort(key=lambda i: (i.captured, i.id), reverse=True)
        return items


class RasterItem(Protocol):
    """What read_rgba needs from an item: NaipItem, and the other COG sources of the imagery router (sentinel2.py)."""

    @property
    def href(self) -> str: ...
    @property
    def epsg(self) -> int: ...
    @property
    def res(self) -> float: ...


def coverage(chip: Sequence[float], item: Sequence[float]) -> float:
    """Share of the chip bbox inside the item bbox (both WGS84)."""
    w, s = max(chip[0], item[0]), max(chip[1], item[1])
    e, n = min(chip[2], item[2]), min(chip[3], item[3])
    if e <= w or n <= s:
        return 0.0
    return (e - w) * (n - s) / ((chip[2] - chip[0]) * (chip[3] - chip[1]))


def choose_items(items: list[NaipItem], wgs: Sequence[float]) -> tuple[list[NaipItem], bool]:
    """(items to read in this order, whether the first one alone should cover the chip). The newest item that holds
    the whole chip; otherwise up to MAX_ITEMS, the newest campaign year first (a chip mixes years only when it must),
    larger overlap first within a year."""
    full = [i for i in items if coverage(wgs, i.bbox) >= FULL]
    if full:
        return [full[0]], True
    y0 = items[0].captured.year
    ranked = sorted(items, key=lambda i: (i.captured.year != y0, -i.captured.year, -coverage(wgs, i.bbox), i.id))
    return [i for i in ranked if coverage(wgs, i.bbox) > 0][:MAX_ITEMS], False


# ---- window math -------------------------------------------------------------------------------------------------


def overview_factor(native_res: float, target_res: float, max_factor: int = MAX_FACTOR) -> int:
    """Largest power-of-two overview whose pixels are still no coarser than the output pixels."""
    f = 1
    while f < max_factor and native_res * f * 2 <= target_res * (1 + 1e-9):
        f *= 2
    return f


def pixel_window(
    bounds: Sequence[float], transform: Sequence[float], width: int, height: int, pad_px: int = 2
) -> tuple[int, int, int, int] | None:
    """(col0, row0, col1, row1) of the pixels that cover `bounds` (left, bottom, right, top in the raster's CRS),
    grown by pad_px for the resampling kernel and clipped to the raster; None if they do not overlap.
    `transform` = (a, b, c, d, e, f) of a north-up raster (b = d = 0, e < 0)."""
    a, _, c, _, e, f = transform[:6]
    left, bottom, right, top = bounds
    col0 = math.floor((left - c) / a) - pad_px
    col1 = math.ceil((right - c) / a) + pad_px
    row0 = math.floor((top - f) / e) - pad_px
    row1 = math.ceil((bottom - f) / e) + pad_px
    col0, row0 = max(col0, 0), max(row0, 0)
    col1, row1 = min(col1, width), min(row1, height)
    if col1 <= col0 or row1 <= row0:
        return None
    return col0, row0, col1, row1


def mosaic(layers: Sequence[np.ndarray | None]) -> tuple[np.ndarray | None, list[int]]:
    """Paste RGBA layers (px, px, 4) in order: each fills only the holes left by the ones before it.
    Returns (image or None, indices of the layers that contributed)."""
    img: np.ndarray | None = None
    used: list[int] = []
    for k, layer in enumerate(layers):
        if layer is None:
            continue
        if img is None:
            if layer[..., 3].any():
                img = layer.copy()
                used.append(k)
            continue
        hole = (img[..., 3] == 0) & (layer[..., 3] > 0)
        if hole.any():
            img[hole] = layer[hole]
            used.append(k)
        if (img[..., 3] > 0).mean() >= FULL:
            break
    return img, used


# ---- reads -------------------------------------------------------------------------------------------------------


def _open_path(href: str, token: str | None) -> str:
    if href.startswith(("http://", "https://")):
        return f"/vsicurl/{href}?{token}" if token else f"/vsicurl/{href}"
    return href


def read_rgba(
    item: RasterItem, merc: Sequence[float], px: int, token: str | None = None, timeout_s: float = 30
) -> np.ndarray | None:
    """The item resampled onto the chip's px x px Web Mercator grid: RGBA uint8 (px, px, 4), alpha 0 where the item
    has no data. None if the item does not overlap the chip. Blocking (GDAL): run it in a thread.
    Raises NaipAuthError when the blob store refuses the read."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.errors import RasterioIOError
    from rasterio.transform import from_bounds
    from rasterio.warp import reproject, transform_bounds
    from rasterio.windows import Window

    crs = f"EPSG:{item.epsg}"
    bounds = transform_bounds("EPSG:3857", crs, *merc, densify_pts=21)
    f = overview_factor(item.res, (bounds[2] - bounds[0]) / px)
    env = GDAL_ENV | {"GDAL_HTTP_TIMEOUT": str(int(timeout_s))}
    path = _open_path(item.href, token)

    def read(opts: dict[str, Any]) -> tuple[Any, Any, Any] | None:
        with rasterio.open(path, **opts) as ds:
            win = pixel_window(bounds, tuple(ds.transform)[:6], ds.width, ds.height)
            if win is None:
                return None
            c0, r0, c1, r1 = win
            # ty does not see rasterio's Window(col_off, row_off, width, height) constructor (as in earthgrep.aef).
            window = Window(c0, r0, c1 - c0, r1 - r0)  # ty: ignore[too-many-positional-arguments]
            return ds.read([1, 2, 3], window=window), ds.window_transform(window), ds.crs

    def refused(e: RasterioIOError) -> bool:  # the path itself can hold "401" (a pytest tmp dir): match without it
        return bool(_AUTH.search(str(e).replace(path, "")))

    try:
        with rasterio.Env(**env):
            try:
                got = read({"overview_level": int(math.log2(f)) - 1} if f > 1 else {})
            except RasterioIOError as e:
                if f == 1 or refused(e):
                    raise
                got = read({})  # a file without that overview: full resolution (slower, still right)
    except RasterioIOError as e:
        if refused(e):
            raise NaipAuthError(str(e)[:300]) from e
        raise
    if got is None:
        return None
    rgb, src_transform, src_crs = got
    # Alpha-weighted bilinear: GDAL averages only pixels with data (alpha band 4), so black no-data never bleeds into
    # the chip and pixels next to an item's edge keep their true colour.
    valid = np.where(rgb.max(axis=0) > 0, 255, 0).astype(np.uint8)
    out = np.zeros((4, px, px), np.uint8)
    reproject(
        np.concatenate([rgb, valid[None]]),
        out,
        src_transform=src_transform,
        src_crs=src_crs,
        dst_transform=from_bounds(merc[0], merc[1], merc[2], merc[3], px, px),
        dst_crs="EPSG:3857",
        resampling=Resampling.bilinear,
        src_alpha=4,
        dst_alpha=4,
    )
    rgba = out.transpose(1, 2, 0).copy()
    a = rgba[..., 3] > 0
    rgba[..., 3] = np.where(a, 255, 0)
    rgba[~a, :3] = 0
    return rgba


_pool: ThreadPoolExecutor | None = None
_pool_lock = threading.Lock()


def read_pool(threads: int) -> ThreadPoolExecutor:
    """One thread pool per process for the blocking GDAL reads (they release the GIL while waiting on the network)."""
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=threads, thread_name_prefix="naip")
        return _pool


# ---- loading the index -------------------------------------------------------------------------------------------

_METADATA_TOKEN = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
_index: NaipIndex | None = None
_index_lock = threading.Lock()


def _download(uri: str, dest: Path, timeout_s: float = 60) -> None:
    """gs://bucket/name with the VM's service account (metadata server), or plain https."""
    import httpx

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(f".{time.time_ns()}.part")
    with httpx.Client(timeout=timeout_s, follow_redirects=True) as c:
        headers = {}
        url = uri
        if uri.startswith("gs://"):
            bucket, _, name = uri.removeprefix("gs://").partition("/")
            tok = c.get(_METADATA_TOKEN, headers={"Metadata-Flavor": "Google"}, timeout=5)
            tok.raise_for_status()
            headers["Authorization"] = f"Bearer {tok.json()['access_token']}"
            from urllib.parse import quote

            url = f"https://storage.googleapis.com/storage/v1/b/{bucket}/o/{quote(name, safe='')}?alt=media"
        with c.stream("GET", url, headers=headers) as r:
            r.raise_for_status()
            with tmp.open("wb") as fh:
                for chunk in r.iter_bytes():
                    fh.write(chunk)
    tmp.replace(dest)


def load_index(uri: str, path: Path | None = None, cache_dir: Path | None = None) -> NaipIndex:
    """The process-wide index: `path` if given (laptops, tests), else `uri` downloaded once into cache_dir (default:
    the temp dir; ~9 MB, < 1 s from the bucket in us-central1). Blocking; thread-safe."""
    global _index
    with _index_lock:
        if _index is not None and (path is None or _index.name == path.name):
            return _index
        if path is None:
            path = (cache_dir or Path(tempfile.gettempdir()) / "earthgrep-naip") / uri.rsplit("/", 1)[-1]
            if not path.exists():
                t0 = time.monotonic()
                _download(uri, path)
                log.info("naip index downloaded", extra={"uri": uri, "ms": int(1000 * (time.monotonic() - t0))})
        _index = NaipIndex.read(path)
        log.info("naip index loaded", extra={"items": len(_index), "index": _index.name})
        return _index


def reset_index() -> None:
    """Forget the loaded index (tests)."""
    global _index
    with _index_lock:
        _index = None


def sas_expiry(token_response: dict) -> float:
    """Unix time at which a Planetary Computer token response ({"token", "msft:expiry"}) expires."""
    raw = str(token_response.get("msft:expiry", "")).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(raw).timestamp()
    except ValueError:
        return datetime.now(UTC).timestamp() + 1800  # unknown: assume the documented minimum lifetime


# ---- building the index (offline: python -m earthgrep_tools build-naip-index) ------------------------------------

STAC_ITEMS_TOKEN = "https://planetarycomputer.microsoft.com/api/sas/v1/token/pcstacitems/items"
STAC_ITEMS_URL = "https://pcstacitems.blob.core.windows.net/items"  # the collection's "geoparquet-items" asset
_PART_YEAR = re.compile(r"part-\d+_(\d{4})-")


def download_snapshot(dest: Path, since_year: int, ipv4_only: bool = False) -> list[Path]:
    """Download the yearly partitions (naip.parquet/part-NNN_<year>-...) from since_year on; ~25 MB each. The
    container needs a SAS token (anonymous reads answer 409); one token request covers every partition."""
    import httpx

    transport = httpx.HTTPTransport(local_address="0.0.0.0") if ipv4_only else None
    dest.mkdir(parents=True, exist_ok=True)
    with httpx.Client(transport=transport, timeout=120, headers={"User-Agent": "earthgrep/0.1"}) as c:
        tok = c.get(STAC_ITEMS_TOKEN).raise_for_status().json()["token"]
        listing = c.get(f"{STAC_ITEMS_URL}?restype=container&comp=list&prefix=naip.parquet/&{tok}")
        names = re.findall(r"<Name>(naip\.parquet/[^<]+\.parquet)</Name>", listing.raise_for_status().text)
        out = []
        for name in sorted(names):
            m = _PART_YEAR.search(name)
            if not m or int(m[1]) < since_year:
                continue
            path = dest / f"naip-{m[1]}.parquet"
            if not path.exists():
                from urllib.parse import quote

                r = c.get(f"{STAC_ITEMS_URL}/{quote(name)}?{tok}")
                path.write_bytes(r.raise_for_status().content)
            out.append(path)
    return out
