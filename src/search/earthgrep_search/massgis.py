"""MassGIS aerial photos from the search box NVMe (POST /v1/massgis/chip, the Massachusetts agent's massgis_look).

infra/aws/massgis/to-nvme.sh copies MassGIS's original zips to <dir>/<set>/*.zip (EARTHGREP_MASSGIS_DIR,
/mnt/index/massgis/raw on the box). Each zip holds one JP2 tile with its own CRS (checked 27 Nov 2026: 2013-2025 are
1,500 m tiles at 15 cm (2025: 7.5 cm on Cape Cod) in NAD83(2011) UTM 18N/19N, EPSG:6347/6348; 2005 is 4,000 m at
50 cm in Mass State Plane, EPSG:26986; all RGB + NIR). GDAL reads them in place through /vsizip/, no unzip.
The MrSID sets (2008/09, 2001, 1990s) are not readable here (GDAL has no MrSID driver): the agent uses MassGIS's web
tiles for those years.

Per set, a tile index (zip, inner JP2, CRS, bounds) is built in a background thread and kept as
<dir>/../index/<set>.json; every 10 min the zips not in it yet are added (the copy may still be running). Until a
set's index is ready its year answers 404, and the agent falls back to the web tiles.
"""

import json
import threading
import time
import warnings
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import rasterio
import rasterio.errors
from pyproj import Transformer
from rasterio.io import MemoryFile
from rasterio.merge import merge
from rasterio.windows import from_bounds

from earthgrep.runlog import get_logger

log = get_logger("search")

# set directory -> flight year (the sets of infra/aws/massgis/years.txt that GDAL can read)
SETS = {
    "coq2025_jp2": 2025,
    "coq2023_15cm_jp2": 2023,
    "coq2021_15cm_jp2": 2021,
    "coq2019_15cm_jp2": 2019,
    "coq2013_30cm_jp2": 2013,
    "coq2005_hm_jp2_lossy": 2005,
}
MAX_TILES = 9  # tiles one chip may merge (1,500 m tiles: a 1,500 m chip touches at most 4)


@dataclass(frozen=True)
class Tile:
    path: str  # /vsizip/<zip>/<inner>.jp2
    crs: str  # "EPSG:6347"
    bounds: tuple[float, float, float, float]  # left, bottom, right, top in crs


def _scan_zip(z: Path) -> Tile | None:
    """The JP2 tile in one MassGIS zip, or None (an index or report zip, or a broken file)."""
    try:
        with zipfile.ZipFile(z) as zf:
            inner = next((n for n in zf.namelist() if n.lower().endswith(".jp2")), None)
        if inner is None:
            return None
        path = f"/vsizip/{z}/{inner}"
        with rasterio.open(path) as ds:
            if ds.crs is None:
                return None
            b = ds.bounds
            return Tile(path, ds.crs.to_string(), (b.left, b.bottom, b.right, b.top))
    except Exception as e:  # a zip still being written by the copy, or not an image
        log.warning("massgis zip skipped", extra={"zip": str(z), "error": repr(e)[:200]})
        return None


class SetIndex:
    def __init__(self, name: str, tiles: list[Tile]) -> None:
        self.name = name
        self.tiles = tiles
        self.by_crs: dict[str, np.ndarray] = {}
        self.paths: dict[str, list[Tile]] = {}
        for t in tiles:
            self.paths.setdefault(t.crs, []).append(t)
        for crs, ts in self.paths.items():
            self.by_crs[crs] = np.array([t.bounds for t in ts], dtype=np.float64)

    def find(self, lon: float, lat: float, half_m: float) -> tuple[str, float, float, list[Tile]] | None:
        """(crs, x, y, tiles that touch the square of half width half_m around the point) in the CRS whose tiles
        contain the point; None if no tile does."""
        for crs, b in self.by_crs.items():
            x, y = _to(crs).transform(lon, lat)
            inside = (b[:, 0] <= x) & (x < b[:, 2]) & (b[:, 1] <= y) & (y < b[:, 3])
            if not inside.any():
                continue
            touch = (b[:, 0] < x + half_m) & (x - half_m < b[:, 2]) & (b[:, 1] < y + half_m) & (y - half_m < b[:, 3])
            return crs, x, y, [self.paths[crs][i] for i in np.flatnonzero(touch)[:MAX_TILES]]
        return None


_transformers: dict[str, Transformer] = {}


def _to(crs: str) -> Transformer:
    if crs not in _transformers:
        _transformers[crs] = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    return _transformers[crs]


class MassgisPhotos:
    """The sets under `root`, indexed in the background; chip() reads a north-up square around a point."""

    def __init__(self, root: Path, index_dir: Path | None = None) -> None:
        self.root = root
        self.index_dir = index_dir or root.parent / "index"
        self.sets: dict[int, SetIndex] = {}  # year -> ready index
        self.status: dict[str, str] = {}  # set -> "ready (n tiles)" / "indexing" / "missing"
        self.lock = threading.Lock()

    def refresh(self) -> None:
        """Index the zips of every set that are not in its index file yet (blocking; run in a thread). A set whose
        copy is still running gets its new zips added; zips without a JP2 are remembered too, as null."""
        for name, year in SETS.items():
            d = self.root / name
            zips = sorted(d.glob("*.zip")) if d.is_dir() else []  # aws s3 sync renames a file only when it is whole
            if not zips:
                self.status[name] = "missing"
                continue
            saved = self.index_dir / f"{name}.json"
            done: dict[str, list[Any] | None] = {}
            if saved.exists():
                try:
                    done = json.loads(saved.read_text())["done"]
                except OSError, ValueError, KeyError, TypeError:
                    done = {}
            new = [z for z in zips if z.name not in done]
            if new or len(done) != len(zips):
                self.status[name] = f"indexing {len(new)} new zips of {len(zips)}"
                t0 = time.monotonic()
                for z in new:
                    t = _scan_zip(z)
                    done[z.name] = None if t is None else [t.path, t.crs, list(t.bounds)]
                names = {z.name for z in zips}
                done = {k: v for k, v in done.items() if k in names}
                self.index_dir.mkdir(parents=True, exist_ok=True)
                tmp = saved.with_suffix(".tmp")
                tmp.write_text(json.dumps({"done": done}))
                tmp.replace(saved)
                log.info("massgis set indexed",
                         extra={"set": name, "zips": len(zips), "new": len(new),
                                "s": round(time.monotonic() - t0, 1)})  # fmt: skip
            tiles = [Tile(v[0], v[1], (v[2][0], v[2][1], v[2][2], v[2][3])) for v in done.values() if v]
            with self.lock:
                self.sets[year] = SetIndex(name, tiles)
            self.status[name] = f"ready ({len(tiles)} tiles)"

    def refresh_loop(self, stop: threading.Event, every_s: float = 600.0) -> None:
        """refresh() now and every 10 min (the copy adds sets for an hour or two; later it changes nothing)."""
        while not stop.is_set():
            try:
                self.refresh()
            except Exception as e:  # never kill the thread: the next round tries again
                log.error("massgis refresh failed", extra={"error": repr(e)[:300]})
            stop.wait(every_s)

    def years(self) -> list[int]:
        with self.lock:
            return sorted(self.sets, reverse=True)

    def chip(self, lon: float, lat: float, year: int, size_m: float, px: int) -> dict[str, Any] | None:
        """A JPEG of the size_m square around the point from that year's set (RGB of the RGB+NIR tiles), with its
        metadata; None if the year is not on disk or no tile covers the point."""
        with self.lock:
            idx = self.sets.get(year)
        if idx is None:
            return None
        hit = idx.find(lon, lat, size_m / 2)
        if hit is None:
            return None
        crs, x, y, tiles = hit
        h = size_m / 2
        bounds = (x - h, y - h, x + h, y + h)
        res = size_m / px
        datasets = [rasterio.open(t.path) for t in tiles]
        try:
            native = min(abs(ds.res[0]) for ds in datasets)
            if len(datasets) == 1:
                ds = datasets[0]
                win = from_bounds(*bounds, transform=ds.transform)
                rgb = ds.read([1, 2, 3], window=win, out_shape=(3, px, px), boundless=True, fill_value=0)
            else:
                arr, _ = merge(datasets, bounds=bounds, res=res, indexes=[1, 2, 3], nodata=0)
                rgb = arr[:, :px, :px]
        finally:
            for ds in datasets:
                ds.close()
        if not rgb.any():
            return None
        return {
            "jpeg": encode_jpeg(rgb.astype(np.uint8)),
            "year": year,
            "set": idx.name,
            "crs": crs,
            "m_per_px": round(max(res, native), 3),
            "native_m_per_px": round(native, 3),
            "size_m": size_m,
            "tiles": [Path(t.path.split("/vsizip/", 1)[1]).parent.name for t in tiles],
        }


def encode_jpeg(rgb: np.ndarray, quality: int = 85) -> bytes:
    """JPEG bytes of a (3, h, w) uint8 array, through GDAL (the search image has no Pillow)."""
    _, h, w = rgb.shape
    with warnings.catch_warnings(), MemoryFile() as mem:
        warnings.simplefilter("ignore", rasterio.errors.NotGeoreferencedWarning)  # a plain JPEG, no georeference
        with mem.open(driver="JPEG", width=w, height=h, count=3, dtype="uint8", QUALITY=str(quality)) as dst:
            dst.write(rgb)
        return mem.read()
