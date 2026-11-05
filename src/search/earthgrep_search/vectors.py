"""Seed vectors for /v1/vectors, read straight from Google's public AlphaEarth COGs (never from the index).

Which cell: the 40 m cell (D6 grid, earthgrep.grid) containing the point, in the UTM zone whose 6-degree longitude
band contains that cell's centre. That is the zone rule of the index build (D14: neighbouring zones' tiles overlap by
~100 m, and the build keeps a cell only in its own band's tile), so a point gets exactly the cell, and the bytes, that
the index stores there.

Which bytes: the tile of that zone whose UTM bounds contain the cell centre (aef_index.parquet), read at its internal
overview for the level (40 m = OVERVIEW_LEVEL 1, 2048 x 2048 px). Pixel row/col come from the overview's own affine
transform: AEF tiles are stored south-up (e > 0), and nothing here assumes either orientation.

Reads: a COG block is 1024 x 1024 px with the 64 bands interleaved by band, so one pixel costs 64 compressed block
reads, but every other pixel of that block is then free. The cache therefore holds whole blocks as int8
[1024, 1024, 64] (64 MiB): an LRU in RAM (RamLru) in front of an LRU on local disk (.npy, DiskBudget). Distinct blocks
are fetched in parallel threads (GDAL releases the GIL). A reader has its own RAM and disk budget by default; the
search service gives the readers of every layer but the default one a single shared budget (SharedBlocks,
EARTHGREP_BLOCK_CACHE_OTHER_RAM / _OTHER_DISK_GB), so nine older years do not each take 40 GB of disk and 1.5 GB of RAM.

Polygons: the 40 m cells whose centres lie inside, a seeded sample of at most max_cells_per_polygon of them, and the
normalised mean of their decoded vectors (masked cells are skipped).
"""

import hashlib
import json
import os
import threading
import time
import zlib
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow.parquet as pq
import requests
from pyproj import Transformer

from earthgrep.aef import DIM, GDAL_ENV, INDEX_SOURCES, MASKED, decode, tile_url
from earthgrep.grid import E0
from earthgrep.levels import overview_index
from earthgrep.runlog import get_logger

log = get_logger("search.vectors")

Block = tuple[str, int, int]  # (tile url, block row, block col)


@cache
def _fwd(epsg: int) -> Transformer:
    return Transformer.from_crs(4326, epsg, always_xy=True)


@cache
def _inv(epsg: int) -> Transformer:
    return Transformer.from_crs(epsg, 4326, always_xy=True)


def utm_epsg(zone: np.ndarray, lat: np.ndarray) -> np.ndarray:
    return np.where(np.asarray(lat) >= 0, 32600, 32700) + zone


def locate_cells(lon: np.ndarray, lat: np.ndarray, level_m: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(epsg, x, y) of the centre of the level_m cell containing each point, in the UTM zone whose longitude band
    holds that centre (the D14 rule of the index build)."""
    lon, lat = np.asarray(lon, float), np.asarray(lat, float)
    zone = np.clip(np.floor((lon + 180) / 6).astype(np.int64) + 1, 1, 60)
    cx, cy = np.empty(len(lon)), np.empty(len(lon))
    for _ in range(2):  # a centre just outside its band moves to the neighbouring zone (at most once)
        epsg = utm_epsg(zone, lat)
        for e in np.unique(epsg).tolist():
            s = epsg == e
            x, y = _fwd(e).transform(lon[s], lat[s])
            cx[s] = E0 + (np.floor((x - E0) / level_m) + 0.5) * level_m
            cy[s] = (np.floor(y / level_m) + 0.5) * level_m
        clon = np.empty(len(lon))
        for e in np.unique(epsg).tolist():
            s = epsg == e
            clon[s] = _inv(e).transform(cx[s], cy[s])[0]
        west = -180.0 + 6 * (zone - 1)
        moved = np.where(clon < west, -1, np.where(clon >= west + 6, 1, 0))
        if not moved.any():
            break
        zone = np.clip(zone + moved, 1, 60)
    return utm_epsg(zone, lat), cx, cy


class TileTable:
    """The year's tiles from the AEF tile index: EPSG code, UTM bounds and HTTPS URL, as numpy arrays."""

    def __init__(self, cache_dir: Path, year: int, source: str = "gcs") -> None:
        url, name = INDEX_SOURCES[source]
        path = Path(cache_dir) / name
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            t0 = time.time()
            tmp = path.with_suffix(f".{threading.get_ident()}.tmp")  # readers of several years may download it at once
            with requests.get(url, stream=True, timeout=300) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for b in r.iter_content(1 << 20):
                        f.write(b)
            os.replace(tmp, path)
            log.info("tile index downloaded", extra={"url": url, "seconds": round(time.time() - t0, 1)})
        cols = ["crs", "path", "year", "utm_west", "utm_south", "utm_east", "utm_north"]
        t = pq.read_table(path, columns=cols).to_pandas()
        t = t[t.year == year]
        self.epsg = t.crs.str.removeprefix("EPSG:").astype(np.int64).to_numpy()
        self.bounds = t[["utm_west", "utm_south", "utm_east", "utm_north"]].to_numpy(float)
        self.urls = [tile_url(p) for p in t.path]
        self.year = year

    def find(self, epsg: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """Row of the tile of zone `epsg` containing each UTM point, or -1."""
        out = np.full(len(x), -1, np.int64)
        for e in np.unique(epsg).tolist():
            rows = np.flatnonzero(self.epsg == e)
            pts = np.flatnonzero(epsg == e)
            if not len(rows):
                continue
            b = self.bounds[rows]
            inside = (
                (b[None, :, 0] <= x[pts, None])
                & (x[pts, None] < b[None, :, 2])
                & (b[None, :, 1] <= y[pts, None])
                & (y[pts, None] < b[None, :, 3])
            )
            hit = inside.any(1)
            out[pts[hit]] = rows[inside[hit].argmax(1)]
        return out


@dataclass(frozen=True)
class TileGeo:
    transform: tuple[float, ...]  # affine of the overview, rasterio order a..f
    width: int
    height: int
    block_w: int
    block_h: int


class RamLru:
    """Decoded blocks in RAM, least recently used dropped beyond `blocks` (shared by several BlockCaches: the key
    carries the level)."""

    def __init__(self, blocks: int) -> None:
        self.blocks = blocks
        self.items: OrderedDict[tuple, np.ndarray] = OrderedDict()
        self.lock = threading.Lock()

    def get(self, key: tuple) -> np.ndarray | None:
        with self.lock:
            arr = self.items.get(key)
            if arr is not None:
                self.items.move_to_end(key)
            return arr

    def put(self, key: tuple, arr: np.ndarray) -> None:
        if not self.blocks:
            return
        with self.lock:
            self.items[key] = arr
            self.items.move_to_end(key)
            while len(self.items) > self.blocks:
                self.items.popitem(last=False)

    def __len__(self) -> int:
        return len(self.items)


class DiskBudget:
    """The .npy blocks of one or more cache directories: at most `bytes` over all of them, least recently used
    (mtime) deleted first."""

    def __init__(self, gb: float) -> None:
        self.bytes = int(gb * 1e9)
        self.dirs: list[Path] = []
        self.lock = threading.Lock()  # one eviction at a time

    def add(self, d: Path) -> None:
        with self.lock:
            if d not in self.dirs:
                self.dirs.append(d)

    def used(self) -> int:
        return sum(size for _, size, _ in self._files())

    def _files(self) -> list[tuple[float, int, Path]]:
        files = []
        for d in list(self.dirs):
            for f in d.glob("*.npy"):
                try:
                    st = f.stat()
                except FileNotFoundError:
                    continue
                files.append((st.st_mtime, st.st_size, f))
        return files

    def evict(self) -> None:
        """Delete the least recently used .npy blocks until they fit. Runs in many read threads at once: one at a
        time, and a file another process or a manual clean-up removed is skipped (a FileNotFoundError here used to
        fail the whole /v1/vectors request with a 500 once the cache was full)."""
        with self.lock:
            files = sorted(self._files(), key=lambda t: t[0])
            total = sum(size for _, size, _ in files)
            for _, size, f in files:
                if total <= self.bytes:
                    break
                f.unlink(missing_ok=True)
                total -= size


class SharedBlocks:
    """One RAM LRU and one disk budget for several readers (the search service's older years and other levels)."""

    def __init__(self, ram_blocks: int, disk_gb: float) -> None:
        self.ram = RamLru(ram_blocks)
        self.disk = DiskBudget(disk_gb)
        self.disk_gb = disk_gb


class BlockCache:
    """int8 [h, w, 64] COG blocks at one overview level: RAM LRU -> disk LRU -> HTTPS range reads (parallel).
    `shared` replaces ram_blocks and disk_gb by a budget shared with other BlockCaches."""

    def __init__(
        self,
        cache_dir: Path | None,
        level_m: int,
        ram_blocks: int,
        disk_gb: float,
        threads: int,
        band_threads: int = 64,
        shared: SharedBlocks | None = None,
    ) -> None:
        self.ov = overview_index(level_m) - 1  # GDAL OVERVIEW_LEVEL: 0 = the first overview (20 m)
        self.level_m = level_m
        if shared is not None:
            ram_blocks, disk_gb = shared.ram.blocks, shared.disk_gb
        self.ram_blocks = ram_blocks
        self.ram = shared.ram if shared is not None else RamLru(ram_blocks)
        self.disk = shared.disk if shared is not None else DiskBudget(disk_gb)
        self.disk_dir = Path(cache_dir) / f"aef-blocks-l{level_m}" if cache_dir and disk_gb > 0 else None
        self.disk_bytes = self.disk.bytes
        self.geo: dict[str, TileGeo] = {}
        self.lock = threading.Lock()
        self.evict_lock = threading.Lock()
        self.inflight: dict[Block, Future] = {}
        self.pool = ThreadPoolExecutor(threads, thread_name_prefix="aef-read")  # blocks
        self.band_pool = ThreadPoolExecutor(band_threads, thread_name_prefix="aef-band")  # bands of those blocks
        self.stats = {"ram_hits": 0, "disk_hits": 0, "fetched": 0, "fetch_s": 0.0}
        if self.disk_dir:
            self.disk_dir.mkdir(parents=True, exist_ok=True)
            self.disk.add(self.disk_dir)

    def _open(self, url: str) -> Any:
        import rasterio

        return rasterio.open(url, OVERVIEW_LEVEL=self.ov)

    def tile_geo(self, url: str) -> TileGeo:
        if url not in self.geo:
            import rasterio

            meta = self._disk_path_meta(url)
            if meta and meta.exists():
                g = TileGeo(**json.loads(meta.read_text()))
            else:
                with rasterio.Env(**GDAL_ENV), self._open(url) as src:
                    if src.res != (self.level_m, self.level_m):
                        raise ValueError(f"{url}: overview {self.ov} is {src.res} m, expected {self.level_m} m")
                    bh, bw = src.block_shapes[0]
                    g = TileGeo(tuple(src.transform)[:6], src.width, src.height, bw, bh)
                if meta:
                    meta.write_text(json.dumps(g.__dict__))
            self.geo[url] = g
        return self.geo[url]

    def _disk_path_meta(self, url: str) -> Path | None:
        return self.disk_dir / f"{_key(url)}.json" if self.disk_dir else None

    def _disk_path(self, b: Block) -> Path | None:
        return self.disk_dir / f"{_key(b[0])}-{b[1]}-{b[2]}.npy" if self.disk_dir else None

    def _fetch(self, b: Block) -> np.ndarray:
        import rasterio
        from rasterio.errors import RasterioIOError
        from rasterio.windows import Window

        p = self._disk_path(b)
        if p is not None and p.exists():
            try:
                arr = np.load(p)
                os.utime(p)
            except FileNotFoundError:  # evicted by another thread since exists(): read it again below
                pass
            else:
                with self.lock:
                    self.stats["disk_hits"] += 1
                return arr
        url, br, bc = b
        g = self.tile_geo(url)
        x0, y0 = bc * g.block_w, br * g.block_h
        # ty does not see rasterio's Window(col_off, row_off, width, height) constructor (as in earthgrep.aef).
        win = Window(x0, y0, min(g.block_w, g.width - x0), min(g.block_h, g.height - y0))  # ty: ignore[too-many-positional-arguments]
        t0 = time.time()

        def band(i: int) -> np.ndarray:
            for attempt in range(1, 4):
                try:
                    with rasterio.Env(**GDAL_ENV), self._open(url) as src:
                        return src.read(i, window=win)
                except RasterioIOError:
                    if attempt == 3:
                        raise
                    time.sleep(attempt)
            raise AssertionError("unreachable")

        # One request per band in parallel: a whole-block read fetched the 64 band blocks one after another,
        # 0.6-5.5 s per block on eg-core; per band in parallel ~0.65 s (docs/ms2/search.md).
        arr = np.stack(list(self.band_pool.map(band, range(1, DIM + 1))), axis=-1)
        with self.lock:
            self.stats["fetched"] += 1
            self.stats["fetch_s"] += time.time() - t0
        if p is not None:
            tmp = p.with_suffix(f".{threading.get_ident()}.tmp")
            with open(tmp, "wb") as f:
                np.save(f, arr)
            os.replace(tmp, p)
            self._evict_disk()
        return arr

    def _evict_disk(self) -> None:
        """Delete the least recently used .npy blocks until the cache (or the shared budget) fits (DiskBudget)."""
        if self.disk_dir:
            self.disk.evict()

    def get_many(self, blocks: list[Block]) -> dict[Block, np.ndarray]:
        """All requested blocks, fetching the missing ones in parallel (each block at most once at a time)."""
        out: dict[Block, np.ndarray] = {}
        waits: dict[Block, Future] = {}
        with self.lock:
            for b in dict.fromkeys(blocks):
                hit = self.ram.get((self.level_m, *b))
                if hit is not None:
                    out[b] = hit
                    self.stats["ram_hits"] += 1
                elif b in self.inflight:
                    waits[b] = self.inflight[b]
                else:
                    waits[b] = self.inflight[b] = self.pool.submit(self._fetch, b)
        for b, fut in waits.items():
            try:
                arr = fut.result()
            finally:
                with self.lock:
                    self.inflight.pop(b, None)
            out[b] = arr
            self.ram.put((self.level_m, *b), arr)
        return out


def _key(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:16]


def sample_polygon(geom: Any, max_cells: int, level_m: int, seed_key: str) -> tuple[np.ndarray, np.ndarray]:
    """(lon, lat) of the centres of at most max_cells level_m cells whose centres lie inside geom (WGS84 shapely
    Polygon/MultiPolygon), on the grid of the UTM zone of the polygon's representative point. A seeded sample
    (seed from seed_key) when more cells qualify; the cell under the representative point when none does."""
    import shapely

    rp = geom.representative_point()
    epsg = int(locate_cells(np.array([rp.x]), np.array([rp.y]), level_m)[0][0])
    g = shapely.transform(geom, lambda xy: np.column_stack(_fwd(epsg).transform(xy[:, 0], xy[:, 1])))
    minx, miny, maxx, maxy = g.bounds
    c0, c1 = int(np.floor((minx - E0) / level_m)), int(np.floor((maxx - E0) / level_m))
    r0, r1 = int(np.floor(miny / level_m)), int(np.floor(maxy / level_m))
    rng = np.random.default_rng(zlib.crc32(seed_key.encode()))
    n_grid = (c1 - c0 + 1) * (r1 - r0 + 1)
    if n_grid <= 4_000_000:
        cc, rr = np.meshgrid(np.arange(c0, c1 + 1), np.arange(r0, r1 + 1))
        cc, rr = cc.ravel(), rr.ravel()
    else:  # huge polygon: draw candidate cells instead of enumerating the whole grid
        cc = rng.integers(c0, c1 + 1, 200_000)
        rr = rng.integers(r0, r1 + 1, 200_000)
    xs, ys = E0 + (cc + 0.5) * level_m, (rr + 0.5) * level_m
    inside = shapely.contains_xy(g, xs, ys)
    xs, ys = xs[inside], ys[inside]
    if len(xs) > max_cells:
        pick = np.sort(rng.choice(len(xs), size=max_cells, replace=False))
        xs, ys = xs[pick], ys[pick]
    if not len(xs):
        lon, lat = np.array([rp.x]), np.array([rp.y])
        return lon, lat
    lon, lat = _inv(epsg).transform(xs, ys)
    return np.asarray(lon), np.asarray(lat)


class VectorReader:
    """Points/polygons -> decoded, normalised 64-d vectors from the source COGs (see the module docstring)."""

    def __init__(
        self,
        cache_dir: Path,
        year: int = 2024,
        level_m: int = 40,
        source: str = "gcs",
        ram_blocks: int = 24,
        disk_gb: float = 20.0,
        threads: int = 16,
        band_threads: int = 64,
        shared: SharedBlocks | None = None,
        index_dir: Path | None = None,
    ) -> None:
        self.cache_dir, self.year, self.level_m, self.source = Path(cache_dir), year, level_m, source
        self.index_dir = Path(index_dir) if index_dir is not None else self.cache_dir  # where the tile index lives
        self.blocks = BlockCache(self.cache_dir, level_m, ram_blocks, disk_gb, threads, band_threads, shared)
        self._tiles: TileTable | None = None
        self._lock = threading.Lock()

    @property
    def tiles(self) -> TileTable:
        with self._lock:
            if self._tiles is None:
                self._tiles = TileTable(self.index_dir, self.year, self.source)
            return self._tiles

    def read_cells(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        """int8 [n, 64] stored values of the cell under each point; -128 rows where masked or outside every tile."""
        lon, lat = np.asarray(lon, float), np.asarray(lat, float)
        out = np.full((len(lon), DIM), MASKED, np.int8)
        if not len(lon):
            return out
        epsg, cx, cy = locate_cells(lon, lat, self.level_m)
        t = self.tiles.find(epsg, cx, cy)
        where: list[tuple[int, Block, int, int]] = []
        geos = {}
        for u in np.unique(t[t >= 0]).tolist():
            url = self.tiles.urls[u]
            geos[u] = self.blocks.pool.submit(self.blocks.tile_geo, url)
        for i in np.flatnonzero(t >= 0).tolist():
            url = self.tiles.urls[t[i]]
            g = geos[t[i]].result()
            a, _, x0, _, e, y0 = g.transform
            col, row = int(np.floor((cx[i] - x0) / a)), int(np.floor((cy[i] - y0) / e))
            if not (0 <= row < g.height and 0 <= col < g.width):
                continue
            b = (url, row // g.block_h, col // g.block_w)
            where.append((i, b, row % g.block_h, col % g.block_w))
        got = self.blocks.get_many([w[1] for w in where])
        for i, b, r, c in where:
            out[i] = got[b][r, c]
        return out

    def vectors(self, points: list[dict], polygons: list[dict], max_cells: int) -> list[dict]:
        """Items as in the contract: {id, lon, lat, n_cells, vector, valid}, points first, then polygons."""
        from shapely.geometry import shape
        from shapely.validation import make_valid

        lons, lats = [], []
        items = []
        for p in points:
            items.append({"id": p["id"], "lon": p["lon"], "lat": p["lat"]})
            lons.append([p["lon"]])
            lats.append([p["lat"]])
        for p in polygons:
            g = shape(p["geometry"])
            if not g.is_valid:
                g = make_valid(g)
            rp = g.representative_point()
            items.append({"id": p["id"], "lon": round(rp.x, 6), "lat": round(rp.y, 6)})
            seed_key = json.dumps(p["geometry"], sort_keys=True)
            lo, la = sample_polygon(g, max_cells, self.level_m, seed_key)
            lons.append(lo)
            lats.append(la)
        if not items:
            return []
        sizes = [len(x) for x in lons]
        raw = self.read_cells(np.concatenate(lons), np.concatenate(lats))
        start = 0
        for item, n in zip(items, sizes, strict=True):
            rows = raw[start : start + n]
            start += n
            valid = rows[:, 0] != MASKED
            if not valid.any():
                item.update(n_cells=0, vector=None, valid=False)
                continue
            vec = decode(rows[valid])
            if len(vec) > 1:
                m = vec.mean(axis=0)
                vec = (m / np.linalg.norm(m)).astype(np.float32)
            else:
                vec = vec[0]
            item.update(n_cells=int(valid.sum()), vector=[float(v) for v in vec], valid=True)
        return items
