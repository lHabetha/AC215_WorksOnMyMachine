"""Polygon scope masks (search agent v2, P20 / P21): POST /v1/scopes stores a polygon as the layer's cells inside it.

A mask is made once per (polygon, layer, build) and kept on disk under <scopes_dir>/<layer>/<scope_id>/:
    info.json       ScopeInfo + build_id + the polygon
    counts.npy      int64 [R, k]: in-scope cells per cluster of each touched region (the plan's budget unit)
    {REGION}.rows   uint32, sorted: the region's row numbers inside the polygon (row = position in {REGION}.bin)
The scan (earthgrep_search.scanv2) then reads only those rows. scope_id is a hash of polygon, layer and build, so
re-posting the same polygon gives the same id, and a new build gives a new one; an id the box does not hold (instance
store wiped, other build) reads as unknown and the caller posts the polygon again.

Making it: the regions a polygon touches come from each region's cell extent per UTM zone (min/max row and col of
its cells). Within a touched region only the cells in grid blocks the polygon touches are read
(earthgrep_search.scopegrid: a per-region index of rows by 2.56 km block, built once per build), so a mask's cost
follows the polygon's area. A start-up thread (warm()) builds every region's grid, which also gives the exact extents
(bounds-<build_id>.json); until then a quick extent from at most 64 ids per cluster, padded by QUICK_PAD_M, decides
which regions are touched (k-means clusters are not spatial, so the pad errs wide), and a touched region without a
grid gets one on the spot (up to BUILD_NOW_MAX_CELLS per request). A cell is inside when its centre is
(rasterized at cell size on the zone's grid, like the build's region labels; huge boxes fall back to point-in-polygon
tests).

Layers read from S3 (earthgrep_search.remote, the older 40 m years): their mirror holds only what queries fetched, so
their own extents and grids cannot be read. Region ids are the same in every year (cells are labelled by place), so
the touched regions come from a local layer's extents (`extents`), then `prepare` fetches the ids of those regions
(1/9 of their bytes, remote.Mirror.fetch_ids) and every id of them is tested (no grid: a remote layer's grid would
cost 4 bytes per cell of disk the mirror cache needs). The mask has the same format as a local one; the scan then
fetches only its cells (remote.plan_pages). A scope stored for one layer is found on any other by its id (find()):
the service makes the same polygon's mask on the asked layer (earthgrep_search.app).
"""

import hashlib
import json
import re
import shutil
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

from earthgrep.grid import E0
from earthgrep_search.index import ROW_BYTES, Build
from earthgrep_search.scanv2 import Scope
from earthgrep_search.scopegrid import build_grid, candidate_rows, clean_stale, ids_at, load_grid, region_ids
from earthgrep_search.sites import unpack_ids

RASTER_MAX_PX = 64_000_000  # bigger zone boxes: shapely.contains_xy on the candidate cells instead
CHUNK_CELLS = 1 << 24
QUICK_PER_CLUSTER = 64  # ids per cluster for the quick extent
QUICK_PAD_M = 20_000  # the quick extent's pad
BUILD_NOW_MAX_CELLS = 500_000_000  # grids built inside one request (~1 min); more: "retry" until warm() has them


class ScopeTooBig(ValueError):
    pass


def quick_ids(build: Build, r: int) -> list[np.ndarray]:
    """At most QUICK_PER_CLUSTER ids of each cluster, spread evenly over its rows."""
    words = np.memmap(build.bin(r), dtype="<u8", mode="r")
    n = build.counts[r]
    m = np.minimum(n, QUICK_PER_CLUSTER)
    c = np.repeat(np.arange(len(n)), m)
    k = np.arange(int(m.sum())) - np.repeat(np.cumsum(m) - m, m)
    return [np.asarray(words[(build.offsets[r, c] + n[c] * 64) // 8 + k * n[c] // m[c]])]


def region_bounds(build: Build, r: int, quick: bool = False) -> list[list[int]]:
    """[[zone, south, row_min, row_max, col_min, col_max], ...]: the region's cell extent in each UTM zone (quick:
    from a sample, padded by QUICK_PAD_M)."""
    ext: dict[tuple[int, int], list[int]] = {}
    for ids in quick_ids(build, r) if quick else region_ids(build, r):
        u = unpack_ids(ids)
        key = u["zone"] * 2 + u["south"]
        for k in np.unique(key).tolist():
            s = key == k
            rr, cc = u["row"][s], u["col"][s]
            e = [int(rr.min()), int(rr.max()), int(cc.min()), int(cc.max())]
            o = ext.get((k // 2, k % 2), e)
            ext[(k // 2, k % 2)] = [min(o[0], e[0]), max(o[1], e[1]), min(o[2], e[2]), max(o[3], e[3])]
    p = int(np.ceil(QUICK_PAD_M / build.level_m)) if quick else 0
    return [[z, s, e[0] - p, e[1] + p, e[2] - p, e[3] + p] for (z, s), e in sorted(ext.items())]


def _zone_geom(geom: Any, zone: int, south: int) -> Any:
    import shapely
    from pyproj import Transformer

    t = Transformer.from_crs(4326, (32700 if south else 32600) + zone, always_xy=True)
    return shapely.transform(geom, lambda xy: np.column_stack(t.transform(xy[:, 0], xy[:, 1])))


def inside(ids: np.ndarray, geom: Any, level_m: int) -> np.ndarray:
    """Bool [n]: the cell centre lies inside the WGS84 polygon (tested on each cell's own UTM grid)."""
    import shapely
    from affine import Affine
    from rasterio.features import rasterize

    u = unpack_ids(ids)
    out = np.zeros(len(ids), bool)
    key = u["zone"] * 2 + u["south"]
    for k in np.unique(key).tolist():
        sel = np.flatnonzero(key == k)
        g = _zone_geom(geom, k // 2, k % 2)
        x0, y0, x1, y1 = g.bounds
        c0, c1 = int(np.floor((x0 - E0) / level_m)), int(np.floor((x1 - E0) / level_m))
        r0, r1 = int(np.floor(y0 / level_m)), int(np.floor(y1 / level_m))
        rr, cc = u["row"][sel], u["col"][sel]
        box = (rr >= r0) & (rr <= r1) & (cc >= c0) & (cc <= c1)
        sel, rr, cc = sel[box], rr[box], cc[box]
        if (r1 - r0 + 1) * (c1 - c0 + 1) <= RASTER_MAX_PX:
            tf = Affine(level_m, 0, E0 + c0 * level_m, 0, -level_m, (r1 + 1) * level_m)  # north-up, row r1 on top
            img = rasterize([g], out_shape=(r1 - r0 + 1, c1 - c0 + 1), transform=tf, dtype="uint8")
            out[sel] = img[r1 - rr, cc - c0].astype(bool)
        else:
            out[sel] = shapely.contains_xy(g, E0 + (cc + 0.5) * level_m, (rr + 0.5) * level_m)
    return out


def touches(bounds: list[list[int]], geom: Any, level_m: int) -> bool:
    from shapely.geometry import box

    for z, s, r0, r1, c0, c1 in bounds:
        rect = box(E0 + c0 * level_m, r0 * level_m, E0 + (c1 + 1) * level_m, (r1 + 1) * level_m)
        if _zone_geom(geom, z, s).intersects(rect):
            return True
    return False


def polygon(geometry: dict) -> Any:
    """The shapely geometry of a GeoJSON polygon; an invalid one is repaired, keeping its polygonal parts."""
    from shapely.geometry import shape
    from shapely.ops import unary_union
    from shapely.validation import make_valid

    geom = shape(geometry)
    if not geom.is_valid:
        geom = unary_union([g for g in getattr(make_valid(geom), "geoms", [make_valid(geom)]) if g.area > 0])
    return geom


SCOPE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def scope_id(geometry: dict, layer: str, build_id: str) -> str:
    key = json.dumps([geometry, layer, build_id], sort_keys=True, separators=(",", ":"))
    return "sc-" + hashlib.sha256(key.encode()).hexdigest()[:24]


class ScopeStore:
    """Masks on disk for every layer, region extents cached per build."""

    def __init__(self, root: Path, max_cells: int, max_read_cells: int) -> None:
        self.root, self.max_cells, self.max_read = Path(root), max_cells, max_read_cells
        self.lock = threading.Lock()
        self.bounds: dict[str, dict[str, list[list[int]]]] = {}  # exact extents per layer/build id
        self.quick: dict[str, dict[str, list[list[int]]]] = {}
        self.grid_locks: dict[tuple[str, str], threading.Lock] = {}

    def grid_dir(self, build: Build) -> Path:
        return self.root / build.layer / f"grid-{build.build_id}"

    def grid(self, build: Build, r: int) -> tuple:
        """The region's block grid (scopegrid.load_grid), built first if missing (one build per region at a time)."""
        name = build.regions[r]
        with self.lock:
            lock = self.grid_locks.setdefault((build.build_id, name), threading.Lock())
        with lock:
            got = load_grid(self.grid_dir(build), name)
            if got is None:
                build_grid(build, r, self.grid_dir(build))
                got = load_grid(self.grid_dir(build), name)
        assert got is not None
        return got

    def _path(self, build: Build) -> Path:
        return self.root / build.layer / f"bounds-{build.build_id}.json"

    def _all(self, build: Build, quick: bool) -> dict[str, list[list[int]]]:
        """Extents of every served hot region: quick (sampled, padded) or exact (from the grids, built if missing).
        Cold regions (read from S3: all of a remote layer's) are left out: their files are sparse until fetched."""
        regions = [r for r in build.region_index(["ALL"]) if build.regions[r] not in build.cold]
        fn = (lambda r: region_bounds(build, r, True)) if quick else (lambda r: self.grid(build, r)[0].zones.tolist())
        with ThreadPoolExecutor(8 if quick else 4) as ex:
            ext = list(ex.map(fn, regions))
        return {build.regions[r]: e for r, e in zip(regions, ext, strict=True)}

    def _bounds(self, build: Build) -> dict[str, list[list[int]]]:
        """The exact extents if computed (memory, then disk), else the quick ones."""
        with self.lock:
            bid = f"{build.layer}/{build.build_id}"  # remote and local layers may share a build id
            if bid not in self.bounds and self._path(build).is_file():
                self.bounds[bid] = json.loads(self._path(build).read_text())
            if bid in self.bounds:
                return self.bounds[bid]
            if bid not in self.quick:
                self.quick[bid] = self._all(build, quick=True)
            return self.quick[bid]

    def warm(self, build: Build) -> None:
        """Build every region's grid once per build (start-up thread), then switch to the exact extents. Grids of
        older builds of the layer are deleted. Done means the grid directory's DONE marker, written last: a bounds
        file alone (written before grids existed, or by an interrupted run) does not count."""
        for old in (self.root / build.layer).glob("grid-*"):
            if old != self.grid_dir(build):
                shutil.rmtree(old, ignore_errors=True)
        clean_stale(self.grid_dir(build))  # temp files of a build a restart interrupted
        done = self.grid_dir(build) / "DONE"
        if done.is_file():
            return
        b = self._all(build, quick=False)  # builds every missing region grid
        self._path(build).parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path(build).with_suffix(f".tmp{threading.get_ident()}")
        tmp.write_text(json.dumps(b))
        tmp.replace(self._path(build))
        with self.lock:
            self.bounds[f"{build.layer}/{build.build_id}"] = b
        done.write_text(json.dumps({"build_id": build.build_id, "regions": len(b)}))

    def get(self, build: Build, sid: str) -> tuple[dict, Scope] | None:
        """(info, scan scope) of a stored mask of this build, or None."""
        d = self.root / build.layer / sid
        if not (d / "info.json").is_file() or "/" in sid or sid.startswith("."):
            return None
        info = json.loads((d / "info.json").read_text())
        if info["build_id"] != build.build_id:
            return None
        regions = [build.regions.index(r) for r in info["regions"]]
        return info, Scope(regions, np.load(d / "counts.npy"), d, sid)

    def find(self, sid: str) -> dict | None:
        """The info (layer, geometry, regions, ...) of a mask stored for any layer, or None."""
        if not SCOPE_ID_RE.match(sid) or not self.root.is_dir():
            return None
        for d in sorted(self.root.iterdir()):
            f = d / sid / "info.json"
            if f.is_file():
                return json.loads(f.read_text())
        return None

    def create(
        self,
        build: Build,
        geometry: dict,
        name: str | None,
        extents: Build | None = None,
        prepare: Callable[[list[int]], object] | None = None,
    ) -> dict:
        """Rasterize the polygon to the layer's cells (or return the stored mask); the ScopeInfo dict. Hot regions use
        their grids. Cold regions (read from S3: all of a remote layer's, or a local layer's cold tier) need
        `extents` (a local layer whose region extents say which of them the polygon touches) and `prepare` (called
        with those regions before their ids are read: the mirror fetches them); every cell of them is a candidate."""
        from pyproj import Geod

        sid = scope_id(geometry, build.layer, build.build_id)
        got = self.get(build, sid)
        if got is not None:
            return got[0]
        geom = polygon(geometry)
        hot = [
            build.regions.index(n)
            for n, e in self._bounds(build).items()
            if n in build.regions and n not in build.cold and touches(e, geom, build.level_m)
        ]
        cold: list[int] = []
        if build.cold and extents is not None:
            cold = [
                build.regions.index(n)
                for n, e in self._bounds(extents).items()
                if n in build.cold and n in build.regions and touches(e, geom, extents.level_m)
            ]
        missing = [r for r in hot if load_grid(self.grid_dir(build), build.regions[r]) is None]
        if int(build.counts[missing].sum()) > min(self.max_read, BUILD_NOW_MAX_CELLS):
            msg = f"the spatial index for {len(missing)} regions is still being built; retry in minutes"
            raise ScopeTooBig(msg)
        cand: dict[int, np.ndarray] = {r: candidate_rows(self.grid(build, r), geom, build.level_m) for r in hot}
        if sum(len(c) for c in cand.values()) > self.max_read:
            raise ScopeTooBig(f"the polygon covers more than {self.max_read:,} cells; use regions")
        if cold:  # every cell of the touched cold regions is a candidate
            if int(build.counts[cold].sum()) > self.max_read:
                raise ScopeTooBig(f"the polygon touches regions with more than {self.max_read:,} cells; use regions")
            if prepare is not None:
                prepare(cold)
        rows, counts, regions = {}, [], []
        for r in sorted(hot + cold):
            row0 = build.offsets[r] // ROW_BYTES
            parts = []
            if r in cold:
                start = 0
                for ids in region_ids(build, r, CHUNK_CELLS):
                    parts.append(start + np.flatnonzero(inside(ids, geom, build.level_m)))
                    start += len(ids)
            for i in range(0, len(cand.get(r, ())), CHUNK_CELLS):
                c = cand[r][i : i + CHUNK_CELLS]
                parts.append(c[inside(ids_at(build, r, c), geom, build.level_m)])
            lst = np.concatenate(parts) if parts else np.empty(0, np.int64)
            if not len(lst):
                continue
            regions.append(r)
            rows[build.regions[r]] = lst.astype("<u4")
            cl = np.searchsorted(row0, lst, side="right") - 1
            counts.append(np.bincount(cl, minlength=build.k).astype(np.int64))
        cells = int(sum(len(x) for x in rows.values()))
        if cells > self.max_cells:
            raise ScopeTooBig(f"the polygon holds {cells:,} cells, more than {self.max_cells:,}; use regions")
        area = abs(Geod(ellps="WGS84").geometry_area_perimeter(geom)[0])
        info = {
            "scope_id": sid,
            "layer": build.layer,
            "name": name,
            "cells": cells,
            "regions": [build.regions[r] for r in regions],
            "area_km2": round(area / 1e6, 3),
            "coverage": round(min(1.0, cells * build.level_m**2 / area), 4) if area else 0.0,
            "bbox": [round(v, 6) for v in geom.bounds],
            "build_id": build.build_id,
            "geometry": geometry,
        }
        d = self.root / build.layer / sid
        tmp = d.with_name(d.name + f".tmp{threading.get_ident()}")
        tmp.mkdir(parents=True, exist_ok=True)
        for reg, lst in rows.items():
            lst.tofile(tmp / f"{reg}.rows")
        np.save(tmp / "counts.npy", np.array(counts, np.int64).reshape(-1, build.k))
        (tmp / "info.json").write_text(json.dumps(info))
        try:
            tmp.rename(d)
        except OSError:  # made meanwhile by another request: same content
            shutil.rmtree(tmp, ignore_errors=True)
        return info
