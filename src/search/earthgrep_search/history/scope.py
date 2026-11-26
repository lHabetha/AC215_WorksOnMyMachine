"""Polygon scopes for change queries: the change store's rows inside a stored scope's polygon.

POST /v1/change with a scope_id (a mask stored by POST /v1/scopes, on any layer) reads only the store rows of cells
inside the polygon. Store rows are in trajectory-cluster order, which says nothing about place, so each store region
gets the block grid the masks use (earthgrep_search.scopegrid: its rows sorted by 2.56 km block, 4 bytes per row),
built for every region in a start-up thread once the store loads (StoreScopes.warm; a request that comes first builds
its own regions) and kept under <scopes_dir>/history/<build_id>/grid/. A polygon is rasterized at
block size, the rows of those blocks are tested exactly (scopes.inside, the masks' rule), and the result, sorted row
numbers per store region, is kept under <scopes_dir>/history/<build_id>/<id>/ for the next query on that polygon.
HistoryStore.change(rows=...) then reads only those rows of each cluster block, so a county reads its own rows, not
its state's.

The store regions to look in are the scope's own regions: region ids are the same in the index and the store (the
store was built from the index's region files, earthgrep_search.history.build), and cell ids are the same in every
year. Grids and row lists of an older store build are deleted when a new one is first used.
"""

import json
import shutil
import threading
import time
from pathlib import Path

import numpy as np

from earthgrep.runlog import get_logger
from earthgrep_search.history.store import HistoryStore
from earthgrep_search.remote import Lease
from earthgrep_search.scopegrid import candidate_rows, clean_stale, load_grid, write_grid
from earthgrep_search.scopes import CHUNK_CELLS, ScopeTooBig, inside, polygon, scope_id
from earthgrep_search.sites import unpack_ids

log = get_logger("search")


class StoreScopes:
    def __init__(self, root: Path, max_read: int) -> None:
        self.root, self.max_read = Path(root), max_read
        self.lock = threading.Lock()
        self.grid_locks: dict[tuple[str, str], threading.Lock] = {}
        self.pruned: set[str] = set()
        self.progress: dict | None = None  # warm(): {build_id, regions, built, done}, for /health

    def dir(self, hist: HistoryStore) -> Path:
        with self.lock:
            if hist.build_id not in self.pruned:  # once per build: drop what older store builds left
                self.pruned.add(hist.build_id)
                for old in self.root.glob("*"):
                    if old.is_dir() and old.name != hist.build_id:
                        shutil.rmtree(old, ignore_errors=True)
        return self.root / hist.build_id

    def warm(self, hist: HistoryStore, stop: threading.Event | None = None) -> None:
        """Build every store region's grid once per store build, largest region first (a start-up thread after the
        store loads: ~30 s per 48 M rows, so a region of 100 M+ rows no longer costs the first scoped /v1/change on it
        a minute or more). A request that needs a region meanwhile waits for its build if it is running, or builds it
        itself (the region's lock: never twice). Temp files an interrupted build left are deleted first."""
        out = self.dir(hist) / "grid"
        gone = clean_stale(out)
        if gone:
            log.info("history grid temp files deleted", extra={"files": len(gone), "dir": str(out)})
        # cold regions (read from S3) get their grid when a polygon first touches them (rows())
        todo = sorted((r for r in hist.regions if r not in hist.cold), key=lambda r: -hist.rows[r])
        self.progress = {"build_id": hist.build_id, "regions": len(todo), "built": 0, "done": False}
        t0 = time.time()
        for r in todo:
            if stop is not None and stop.is_set():
                return
            try:
                self.grid(hist, r)
            except Exception as e:  # the request on this region builds it again (and reports a failure)
                log.error("history grid failed", extra={"region": r, "error": repr(e)})
                continue
            self.progress["built"] += 1
        self.progress["done"] = True
        log.info("history grids ready", extra=self.progress | {"seconds": round(time.time() - t0, 1)})

    def grid(self, hist: HistoryStore, region: str) -> tuple:
        """The store region's block grid (scopegrid.load_grid), built first if missing (one build at a time)."""
        out = self.dir(hist) / "grid"
        with self.lock:
            lock = self.grid_locks.setdefault((hist.build_id, region), threading.Lock())
        with lock:
            got = load_grid(out, region)
            if got is None:
                ids = hist.column(region, "ids")
                spans = range(0, len(ids), CHUNK_CELLS)
                write_grid(region, lambda: (np.asarray(ids[a : a + CHUNK_CELLS]) for a in spans), out)
                log.info("history grid built", extra={"region": region, "rows": len(ids)})
                got = load_grid(out, region)
        assert got is not None
        return got

    def rows(
        self, hist: HistoryStore, geometry: dict, regions: list[str], lease: Lease | None = None
    ) -> dict[str, np.ndarray]:
        """{store region: sorted row numbers (int64) of its cells inside the polygon}, for the store regions among
        `regions` (the scope's). Raises ScopeTooBig past max_read candidate rows. A cold region's ids are fetched
        from S3 first (all of them: its grid is built from them), pinned by `lease`."""
        d = self.dir(hist) / scope_id(geometry, "history", hist.build_id)
        if (d / "info.json").is_file():
            info = json.loads((d / "info.json").read_text())
            return {r: np.fromfile(d / f"{r}.rows", "<u4").astype(np.int64) for r in info["regions"]}
        geom = polygon(geometry)
        names = [r for r in regions if r in hist.rows]
        cand = {}
        for r in names:
            if r in hist.cold:
                if lease is None:
                    raise ScopeTooBig(f"{r} is read from S3: a polygon there needs a lease (the service passes one)")
                hist.fetch_ids(r, lease)
            ids = hist.column(r, "ids")
            level = int(unpack_ids(np.asarray(ids[:1]))["level_m"][0])
            cand[r] = (candidate_rows(self.grid(hist, r), geom, level), level)
        if sum(len(c) for c, _ in cand.values()) > self.max_read:
            raise ScopeTooBig(f"the polygon covers more than {self.max_read:,} changed cells; use regions")
        out = {}
        for r, (c, level) in cand.items():
            ids = hist.column(r, "ids")
            parts = [
                c[i : i + CHUNK_CELLS][inside(np.asarray(ids[c[i : i + CHUNK_CELLS]]), geom, level)]
                for i in range(0, len(c), CHUNK_CELLS)
            ]
            got = np.concatenate(parts) if parts else np.empty(0, np.int64)
            if len(got):
                out[r] = got.astype(np.int64)
        tmp = d.with_name(d.name + f".tmp{threading.get_ident()}")
        tmp.mkdir(parents=True, exist_ok=True)
        for r, lst in out.items():
            lst.astype("<u4").tofile(tmp / f"{r}.rows")
        info = {"regions": sorted(out), "rows": int(sum(len(x) for x in out.values())), "geometry": geometry}
        (tmp / "info.json").write_text(json.dumps(info))
        try:
            tmp.rename(d)
        except OSError:  # made meanwhile by another request: same content
            shutil.rmtree(tmp, ignore_errors=True)
        return out
