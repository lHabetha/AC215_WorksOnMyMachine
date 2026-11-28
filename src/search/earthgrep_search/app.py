"""Search service on eg-core (port 9200 behind the search gate): /v1/search, /v1/change and /v1/vectors.

Contract: docs/ms2/agent-contracts.md, "Vector space" and "Search service". Design and measurements:
docs/ms2/search.md.

- GET  /health      {status: ok | loading | error, component, layer, build_id, loaded, layers, remote_layers, history};
                    always HTTP 200 (compose health checks and the api's probe only look at the status code).
- POST /v1/search   query vector -> sites, over the clustered region shards (earthgrep_search.index, .sites). `layer`
                    picks year and resolution (l40-2025, l320-2017, ...): layers on local disk are loaded at start-up,
                    layers only in EARTHGREP_STORE are read from S3 on demand (earthgrep_search.remote).
- POST /v1/change   query vector + two layers -> sites that became (or stopped being) like the query between them.
                    From the change store when one is loaded (EARTHGREP_HISTORY_DIRS, earthgrep_search.history.store)
                    and holds both years at that resolution; else exact (earthgrep_search.change, both layers on
                    local disk, EARTHGREP_CHANGE=1). `scope_id` (a stored polygon) limits the store's rows to the
                    polygon's cells (earthgrep_search.history.scope).
- POST /v1/scopes   polygon masks, for local layers and for layers read from S3 (scopes.ScopeStore); a scope_id made
                    on one layer works on any other (the same polygon's mask is made there on first use).
- POST /v1/vectors  points / polygons -> vectors from the source COGs (earthgrep_search.vectors).
- POST /search      the old MS1 stub, still 501 (scripts/smoke.sh checks the api's proxy against it).

Every /v1 route needs `X-Internal-Token: $SEARCH_INTERNAL_TOKEN` (401 otherwise); the nginx gate in front checks it
too. /health is open: it is published only on 127.0.0.1 and, through the gate, behind the same token.
The index loads in a background thread at start-up (and retries while /mnt/index is still being copied); /v1/search
answers 503 until it is loaded.
"""

import asyncio
import base64
import dataclasses
import hmac
import json
import math
import os
import threading
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

import numpy as np
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from starlette.concurrency import run_in_threadpool

from earthgrep import coverage, lr
from earthgrep.agent_schemas import LR_EXAMPLE_CELLS, MAX_BEST_CELLS, MAX_POTENTIAL
from earthgrep.runlog import get_logger
from earthgrep.schemas import SearchRequest, SearchResponse
from earthgrep.search_v2 import (
    Cell,
    LrRequest,
    LrResponse,
    MassgisChipRequest,
    MassgisChipResponse,
    SampleRequest,
    SampleResponse,
    ScopeCreate,
    ScopeInfo,
    SearchV2Request,
    SearchV2Response,
    Where,
)
from earthgrep_search import lr_scan, memload, sample, scanv2
from earthgrep_search.cellcache import CellCache, lookup_cells
from earthgrep_search.change import ChangeResult, Condition, RowIndex, change_search
from earthgrep_search.history.scope import StoreScopes
from earthgrep_search.history.store import HistoryStore
from earthgrep_search.index import NONE_REGION, Build, Plan, Scanner, load_build, plan, resolve_build_dir
from earthgrep_search.massgis import MassgisPhotos
from earthgrep_search.remote import (
    LAYER_RE,
    CacheFull,
    Lease,
    Mirror,
    MirrorCache,
    Store,
    TooMuchData,
    build_prefix,
    layer_sources,
    open_store,
    prune,
    split_prefixes,
)
from earthgrep_search.scopes import ScopeStore, ScopeTooBig
from earthgrep_search.settings import SearchSettings
from earthgrep_search.sites import cell_centres, make_sites
from earthgrep_search.vectors import SharedBlocks, VectorReader

LAYER = "l40-2024"
LR_DISCONNECT_POLL_S = 0.5  # how often a running /v1/lr checks that its client is still there
EXCLUDE_M = 200.0  # sites with a cell this close to an `exclude` point are dropped ("~200 m" in the contract)

log = get_logger("search")


# ---- request / response models (docs/ms2/agent-contracts.md) ----


class V1SearchRequest(SearchV2Request):
    """The MS2 body plus the v2 fields (earthgrep.search_v2, contract P07). MS2 callers send none of the v2 fields
    and get the MS2 behaviour; a v2 field answers 501 until P16 / P17 / P21 implement it."""

    model_config = ConfigDict(extra="ignore")  # as before: unknown fields are ignored
    regions: list[str] = Field(default_factory=lambda: ["US"], min_length=1, max_length=700)  # 581 regions + codes


def finite_nonzero(v: list[float]) -> list[float]:
    if not all(math.isfinite(x) for x in v) or not any(v):
        raise ValueError("vector must be 64 finite numbers, not all zero")
    return v


class Site(BaseModel):
    site_id: str
    lon: float
    lat: float
    similarity: float
    cell_count: int
    area_m2: float
    region: str
    bbox: tuple[float, float, float, float]


class SearchStats(BaseModel):
    layer: str = LAYER
    s3_requests: int = 0  # ranged GETs for a layer read from S3 (0 = everything was on local disk)
    s3_bytes: int = 0
    mode: Literal["clusters", "exact"]
    regions: list[str]
    clusters_probed: int
    cells_scanned: int
    bytes_read: int
    ms: float
    build_id: str
    processes: int


class V1SearchResponse(BaseModel):
    sites: list[Site]
    stats: SearchStats


class ChangeCondition(BaseModel):
    """Another concept that must hold in one of the two years, e.g. "was farmland" in layer_from for "farmland
    converted to solar": its score q_c · v must be >= min and/or < max in that layer (calibrate like the lines)."""

    vector: list[float] = Field(min_length=64, max_length=64)
    layer: Literal["from", "to"] = "from"
    min: float | None = Field(None, ge=-1, le=1)
    max: float | None = Field(None, ge=-1, le=1)

    @field_validator("vector")
    @classmethod
    def _finite_nonzero(cls, v: list[float]) -> list[float]:
        return finite_nonzero(v)

    @model_validator(mode="after")
    def _a_bound(self) -> ChangeCondition:
        if self.min is None and self.max is None:
            raise ValueError("a condition needs min, max or both")
        return self


class V1ChangeRequest(BaseModel):
    """Cells where q · v crosses the "is X" line between two layers of the same resolution. gained: X in `layer_to`,
    not in `layer_from`; lost: the reverse. The lines are per year (calibrate them on the seeds' scores in each
    layer, e.g. their 10th percentile); sites are ranked by the score change at their best cell."""

    vector: list[float] = Field(min_length=64, max_length=64)
    layer_from: str = Field(pattern=LAYER_RE.pattern)
    layer_to: str = Field(pattern=LAYER_RE.pattern)
    direction: Literal["gained", "lost"] = "gained"
    line_from: float = Field(ge=-1, le=1)
    line_to: float = Field(ge=-1, le=1)
    regions: list[str] = Field(default_factory=lambda: ["US"], min_length=1, max_length=60)
    k_sites: int = Field(100, ge=1, le=MAX_POTENTIAL)
    scan_fraction: float = Field(0.1, gt=0, le=1)  # of the anchor layer (10 %: plan §4, measured on New England)
    min_cells: int = Field(655_360, ge=0)
    exclude: list[tuple[float, float]] = Field(default_factory=list, max_length=500)
    merge_m: float = Field(120, ge=0, le=2000)
    conditions: list[ChangeCondition] = Field(default_factory=list, max_length=4)
    max_rows: int | None = Field(None, ge=1000, le=1_000_000_000)  # change store rows to read (default per box)
    scope_id: str | None = None  # a stored polygon (POST /v1/scopes, any layer): only its cells; `regions` ignored
    return_cells: bool = False  # each site's best <= MAX_BEST_CELLS cells by change (to refine on their labels)
    # change: rank cells (and sites) by the score change; thing: by the score in the year the cell must be X (gained:
    # layer_to, lost: layer_from), so among the cells that crossed both lines the ones most like X come first
    rank: Literal["change", "thing"] = "change"

    @field_validator("vector")
    @classmethod
    def _finite_nonzero(cls, v: list[float]) -> list[float]:
        return finite_nonzero(v)


class ChangeSite(BaseModel):
    site_id: str
    lon: float
    lat: float
    change: float  # score_to - score_from (gained) or score_from - score_to (lost), at the best cell
    score_from: float
    score_to: float
    conditions: list[float] = []  # each condition's score at the best cell, in request order
    cell_count: int
    area_m2: float
    region: str
    bbox: tuple[float, float, float, float]
    cells: list[Cell] | None = None  # return_cells: the best <= MAX_BEST_CELLS cells, score = change, best first


class ChangeStats(BaseModel):
    layer_from: str
    layer_to: str
    direction: Literal["gained", "lost"]
    mode: Literal["clusters", "exact", "store"]  # store: answered from the change store
    exact: bool | None = None  # store: every cluster that could beat the k-th best cell was read
    regions: list[str]
    clusters_probed: int
    cells_scanned: int
    candidates: int  # anchor-layer cells above their line
    capped: bool  # candidates hit EARTHGREP_CHANGE_MAX_CELLS (raise the line or name fewer regions)
    joined: int  # candidates found in the other layer
    below_line: int  # ... and below its line
    kept: int  # ... and meeting every condition
    rank: Literal["change", "thing"] = "change"  # what ordered the cells and sites (V1ChangeRequest.rank)
    scan_ms: float
    join_ms: float
    ms: float
    build_ids: tuple[str, str]
    processes: int
    scope_id: str | None = None  # the polygon the store's rows were limited to
    cold_regions: list[str] = []  # regions read from S3 (hot/cold tiers): slower
    s3_requests: int = 0
    s3_bytes: int = 0


class V1ChangeResponse(BaseModel):
    sites: list[ChangeSite]
    stats: ChangeStats


class PointIn(BaseModel):
    id: str | int
    lon: float = Field(ge=-180, le=180)
    lat: float = Field(ge=-90, le=90)


class PolygonIn(BaseModel):
    id: str | int
    geometry: dict[str, Any]

    @field_validator("geometry")
    @classmethod
    def _polygon(cls, g: dict[str, Any]) -> dict[str, Any]:
        from shapely.geometry import shape

        if g.get("type") not in ("Polygon", "MultiPolygon"):
            raise ValueError("geometry must be a GeoJSON Polygon or MultiPolygon")
        try:
            s = shape(g)
        except Exception as e:
            raise ValueError(f"invalid GeoJSON geometry: {e}") from e
        if s.is_empty:
            raise ValueError("empty geometry")
        w, so, e, n = s.bounds
        if not (-180 <= w <= e <= 180 and -90 <= so <= n <= 90):
            raise ValueError("coordinates must be WGS84 lon/lat")
        return g


class V1VectorsRequest(BaseModel):
    points: list[PointIn] = Field(default_factory=list, max_length=500)
    polygons: list[PolygonIn] = Field(default_factory=list, max_length=50)
    max_cells_per_polygon: int = Field(25, ge=1, le=25)
    layer: str | None = Field(None, pattern=LAYER_RE.pattern)  # year + resolution; None = the default layer
    return_cells: bool = False  # v2 (P17): each item's cells closest to its mean; 501 until implemented
    cells_per_item: int = Field(LR_EXAMPLE_CELLS, ge=1, le=LR_EXAMPLE_CELLS)
    cell_vectors: bool = False  # return_cells: each cell with its 64 numbers (the agent calibrates change lines)


class VectorItem(BaseModel):
    id: str | int
    lon: float
    lat: float
    n_cells: int
    vector: list[float] | None
    valid: bool
    cells: list[Cell] | None = None  # v2 return_cells: best first, score = closeness to the item's mean


class V1VectorsResponse(BaseModel):
    items: list[VectorItem]
    layer: str
    stats: dict[str, float | int]


# ---- state ----


class State:
    def __init__(self, settings: SearchSettings) -> None:
        self.settings = settings
        self.build: Build | None = None  # the default layer (settings.layer)
        self.scanner: Scanner | None = None
        self.layers: dict[str, tuple[Build, Scanner]] = {}  # every loaded layer, the default one included
        self.remote: dict[str, Mirror] = {}  # layers only in the store, opened on first use
        self.cold: dict[str, Mirror] = {}  # local layers' cold regions (hot/cold tiers): sparse copies from S3
        self.cold_errors: dict[str, str] = {}  # layer -> why its cold regions could not be opened (GET /health)
        self.hot_countries = frozenset(c.upper() for c in settings.hot_countries)
        self._store: Store | None = None
        self._store_opened = False
        self._sources: dict[str, list[str]] | None = None  # remote.layer_sources, listed once
        # the disk all mirrors share: a cap and a free-space floor, least recently used pages evicted
        self.mirrors = MirrorCache(
            int(settings.mirror_max_gb * 1e9), int(settings.mirror_min_free_gb * 1e9), root=settings.mirror_root
        )
        self.layer_lock = threading.Lock()
        self.massgis = MassgisPhotos(settings.massgis_dir) if settings.massgis_dir else None
        self.error: str | None = None
        self.readers: dict[str, VectorReader] = {}
        self.readers_lock = threading.Lock()
        # one RAM and disk budget for the readers of every layer but the default one (settings.block_cache_other_*)
        self.other_blocks = SharedBlocks(settings.block_cache_other_ram, settings.block_cache_other_disk_gb)
        self.vectors = self.reader(settings.layer)
        self.scopes = (
            ScopeStore(settings.scopes_root, settings.scope_max_cells, settings.scope_max_read_cells)
            if (settings.scopes)
            else None
        )  # polygon masks (P20), behind a flag
        self.store_scopes = StoreScopes(settings.scopes_root / "history", settings.scope_max_read_cells)
        self.cells = CellCache(settings.cell_cache)  # cell vectors handed out, for LR (earthgrep_search.cellcache)
        self.rowidx = RowIndex(settings.cache_root / "rowidx")
        self.history: HistoryStore | None = None  # the change store, loaded in the background (load_history)
        self.stop = threading.Event()

    def reader(self, layer: str) -> VectorReader:
        """The COG reader of a layer's year and resolution (l320-2017 -> 2017 at 320 m), made on first use."""
        with self.readers_lock:
            if layer not in self.readers:
                s = self.settings
                level, year = (int(x) for x in layer[1:].split("-"))
                cache = s.cache_root if layer == LAYER else s.cache_root / layer  # l40-2024 keeps its old cache
                self.readers[layer] = VectorReader(
                    cache,
                    year=year,
                    level_m=level,
                    source=s.vectors_source,
                    ram_blocks=s.block_cache_ram,
                    disk_gb=s.block_cache_disk_gb,
                    threads=s.read_threads,
                    band_threads=s.band_threads,
                    shared=None if layer == s.layer else self.other_blocks,
                    index_dir=s.cache_root,  # one copy of the tile index (all years) for every reader
                )
            return self.readers[layer]

    def trim_other_blocks(self) -> None:
        """Count the block caches that other layers' readers left on disk (also of layers not opened yet, e.g. 40 GB
        each from before the shared budget) against that budget, and trim them to it (start-up thread)."""
        s, root = self.settings, self.settings.cache_root
        mine = self.vectors.blocks.disk_dir
        for d in [*sorted(root.glob("l*-*/aef-blocks-l*")), *sorted(root.glob("aef-blocks-l*"))]:
            if d.is_dir() and d != mine and (d.parent == root or LAYER_RE.match(d.parent.name)):
                self.other_blocks.disk.add(d)
        t0 = time.time()
        try:
            before = self.other_blocks.disk.used()
            self.other_blocks.disk.evict()
        except OSError as e:  # the next fetch of an other layer evicts again
            log.error("block cache trim failed", extra={"error": repr(e)})
            return
        log.info(
            "other layers' block caches trimmed",
            extra={"bytes_before": before, "cap_gb": s.block_cache_other_disk_gb}
            | {"seconds": round(time.time() - t0, 1)},
        )

    def load(self) -> None:
        """Load the build (retrying while it is missing), start and warm the scan processes."""
        s = self.settings
        while not self.stop.is_set():
            try:
                path = resolve_build_dir(s.index_root, s.layer, s.index_build)
                t0 = time.time()
                build = self.load_local(path, s.layer)
                scanner = Scanner(build, s.workers or os.cpu_count() or 1, s.chunk_cells)
                scanner.warm_up()
                self.layers[s.layer] = (build, scanner)
                self.scanner = scanner  # the other layers share its processes
                self.load_other_layers()
                # Last: /health says "loaded" (and /v1/search answers) only once every layer and the store's listing
                # are in place, so a caller never sees a layer list that is still filling in.
                self.build, self.error = build, None
                log.info(
                    "index loaded",
                    extra={"build_id": build.build_id, "regions": len(build.regions), "cells": build.cells}
                    | {"processes": scanner.processes, "seconds": round(time.time() - t0, 1)}
                    | {"layers": len(self.layers), "remote_layers": len(self.remote)},
                )
                if self.scopes is not None:
                    threading.Thread(target=self.warm_scopes, name="scope-extents", daemon=True).start()
                return
            except FileNotFoundError as e:
                self.error = str(e)
            except Exception as e:  # a broken build: report it on /health, keep retrying (a new copy may land)
                self.error = repr(e)
                log.error("index load failed", extra={"error": repr(e)})
            self.stop.wait(10)

    def load_history(self) -> None:
        """The change store, if configured; retried every minute while its manifest is missing (the box copies it
        from S3 after boot, infra/aws/search/vm/history-sync.sh). Until then /v1/change keeps its exact path. Then,
        with scopes on, every store region's grid for scope_id (StoreScopes.warm, same thread)."""
        s = self.settings
        while s.history_dirs and not self.stop.is_set():
            try:
                self.history = HistoryStore(
                    s.history_dirs,
                    s.history_threads,
                    store=self.store(),
                    mirror_root=s.mirror_root,
                    cache=self.mirrors,
                    force_cold=self.history_force_cold(),
                    max_fetch_bytes=int(s.max_fetch_gb * 1e9),
                    key=s.history_store_key,
                )
                break
            except FileNotFoundError:
                pass
            except Exception as e:  # a broken store: log it, keep retrying (a new copy may land)
                log.error(
                    "history store load failed", extra={"dirs": [str(d) for d in s.history_dirs], "error": repr(e)}
                )
            self.stop.wait(60)
        if self.history is not None and self.scopes is not None:  # scope_id needs /v1/scopes: grids before asked
            try:
                self.store_scopes.warm(self.history, self.stop)
            except Exception as e:  # requests build the grids they need
                log.error("history grids failed", extra={"error": repr(e)})

    def warm_scopes(self) -> None:
        """Exact region extents of every local layer for scope masks (once per build, cached on disk)."""
        for layer, (build, _) in list(self.layers.items()):
            if layer in self.remote or self.scopes is None:
                continue
            t0 = time.time()
            try:
                self.scopes.warm(build)
                log.info("scope extents ready", extra={"layer": layer, "seconds": round(time.time() - t0, 1)})
            except Exception as e:  # quick extents stay in use
                log.error("scope extents failed", extra={"layer": layer, "error": repr(e)})

    def load_other_layers(self) -> None:
        """Every other layer on local disk (sharing the default layer's scan processes), then the store's listing."""
        s, root = self.settings, self.settings.index_root
        for d in sorted(root.iterdir()) if root.is_dir() else []:
            if d.name == s.layer or not LAYER_RE.match(d.name):
                continue
            try:
                self.layers[d.name] = self._open(self.load_local(resolve_build_dir(root, d.name), d.name))
                log.info("layer loaded", extra={"layer": d.name, "build_id": self.layers[d.name][0].build_id})
            except Exception as e:  # one broken layer must not take the others down
                log.error("layer load failed", extra={"layer": d.name, "error": repr(e)})
        try:
            store = self.store()
            if store is not None:
                remote = {k: v for k, v in self.sources(store).items() if k not in self.layers}
                # older builds and layers now on local disk (but not the cold regions' copies of local layers)
                prune(
                    s.mirror_root,
                    {k: v[0].rsplit("/", 1)[1] for k, v in remote.items()}
                    | {k: m.build_id for k, m in self.cold.items()},
                )
                for layer, keys in remote.items():
                    prefix, _, build_id = keys[0].rsplit("/", 2)
                    self.remote[layer] = Mirror(
                        store, s.mirror_root, layer, build_id, threads=s.fetch_threads, cache=self.mirrors,
                        prefix=prefix, extra=keys[1:],
                    )  # fmt: skip
                log.info("remote layers", extra={"store": s.store, "layers": sorted(self.remote)})
        except Exception as e:  # searches on local layers still work
            log.error("store listing failed", extra={"store": s.store, "error": repr(e)})

    def sources(self, store: Store) -> dict[str, list[str]]:
        """{layer: [build key, ...]} under EARTHGREP_INDEX_PREFIXES (remote.layer_sources: a layer's own build, then
        supplement builds with the same centroids), listed once."""
        if self._sources is None:
            self._sources = layer_sources(store, split_prefixes(self.settings.index_prefixes))
        return self._sources

    def store(self) -> Store | None:
        """The S3 store (EARTHGREP_STORE), opened once; None without one."""
        if not self._store_opened:
            self._store = open_store(self.settings.store)
            self._store_opened = True
        return self._store

    def force_cold(self, layer: str) -> bool:
        """EARTHGREP_COLD_FROM_S3: the cold countries' regions of the 40 m layers come from S3 even when on disk."""
        return self.settings.cold_from_s3 and layer.startswith("l40-")

    def history_force_cold(self) -> list[str]:
        """EARTHGREP_COLD_FROM_S3: the cold countries' change-store regions come from S3 too."""
        if not self.settings.cold_from_s3:
            return []
        for d in self.settings.history_dirs:
            f = Path(d) / "manifest.json"
            if f.is_file():
                names = json.loads(f.read_text())["regions"]
                return [r for r in names if coverage.is_cold(r, self.hot_countries)]
        return []

    def load_local(self, path: Path, layer: str) -> Build:
        """A layer on local disk. Hot/cold tiers (docs/hot-cold-tiers.md): its regions whose .bin is not on disk (the
        sync scripts leave the cold countries' 40 m files in S3), or that are forced cold, get a sparse copy in the S3
        mirror (remote.Mirror with `only`) and are read from S3 on demand. Without a store they are left out."""
        s = self.settings
        names = json.loads((path / "manifest.json").read_text())["regions"]
        force = [r for r in names if self.force_cold(layer) and coverage.is_cold(r, self.hot_countries)]
        missing = [r for r in names if r != NONE_REGION and (r in force or not (path / f"{r}.bin").is_file())]
        cold_dir = None
        if missing:
            store = self.store()
            try:
                if store is None:
                    raise FileNotFoundError("no S3 store (EARTHGREP_STORE)")
                prefix = build_prefix(store, split_prefixes(s.index_prefixes), layer, path.name)
                if prefix is None:
                    raise FileNotFoundError(f"{layer}/{path.name} under none of {s.index_prefixes!r} in the store")
                keys = self.sources(store).get(layer, [])
                # the supplements of this build (index-sync joins them on disk; a missing one is read from S3)
                extra = keys[1:] if keys and keys[0] == f"{prefix}/{layer}/{path.name}" else []
                m = Mirror(
                    store, s.mirror_root, layer, path.name, threads=s.fetch_threads, cache=self.mirrors, only=missing,
                    prefix=prefix, extra=extra,
                )  # fmt: skip
                cold_dir = m.materialize()
                self.cold[layer] = m
            except Exception as e:  # the hot regions still work
                log.error("cold regions unavailable", extra={"layer": layer, "regions": len(missing), "error": repr(e)})
                self.cold_errors[layer] = repr(e)[:500]
                force = []
        build = load_build(path, layer, cold_dir=cold_dir, force_cold=force)
        if build.cold:
            log.info("cold regions from S3", extra={"layer": layer, "regions": len(build.cold), "forced": len(force)})
        return build

    def _open(self, build: Build) -> tuple[Build, Scanner]:
        if self.scanner is None:
            raise RuntimeError("default layer not loaded")
        sc = self.scanner
        return build, Scanner(build, sc.processes, sc.chunk_rows, pool=sc.pool)

    def get_layer(self, layer: str) -> tuple[Build, Scanner, Mirror | None]:
        """A loaded layer; a remote one is materialized on first use. KeyError if neither exists."""
        if layer in self.layers and layer not in self.remote:
            return (*self.layers[layer], self.cold.get(layer))
        mirror = self.remote[layer]
        with self.layer_lock:
            if layer not in self.layers:
                path = mirror.materialize()
                self.layers[layer] = self._open(load_build(path, layer, remote=True))
                log.info("remote layer opened", extra={"layer": layer, "build_id": mirror.build_id})
        return (*self.layers[layer], mirror)

    def prefetch_tiles(self) -> None:
        try:
            n = len(self.vectors.tiles.urls)
            log.info("tile index ready", extra={"tiles": n, "year": self.vectors.year})
        except Exception as e:  # /v1/vectors retries on its next call
            log.error("tile index prefetch failed", extra={"error": repr(e)})


def _state() -> State:
    return app.state.search


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    settings = SearchSettings()
    if not settings.internal_token and not settings.allow_no_token:
        log.warning("SEARCH_INTERNAL_TOKEN is empty: every /v1 request will be refused (EARTHGREP_ALLOW_NO_TOKEN=1)")
    state = State(settings)
    app.state.search = state
    threading.Thread(target=state.load, name="index-load", daemon=True).start()
    threading.Thread(target=state.load_history, name="history-load", daemon=True).start()
    threading.Thread(target=state.trim_other_blocks, name="block-trim", daemon=True).start()
    if state.massgis is not None:  # index the MassGIS sets on the NVMe, again every 10 min while the copy runs
        threading.Thread(target=state.massgis.refresh_loop, args=(state.stop,), name="massgis", daemon=True).start()
    if settings.prefetch_tile_index:
        threading.Thread(target=state.prefetch_tiles, name="tile-index", daemon=True).start()
    yield
    state.stop.set()
    if state.scanner:
        state.scanner.close()


app = FastAPI(title="earthgrep-search", version="0.2.0", lifespan=lifespan)
LOAD = memload.Load()


@app.middleware("http")
async def track_load(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """Each /v1/ request's time, disk reads and overlap (memload; GET /health "memory")."""
    if not request.url.path.startswith("/v1/"):
        return await call_next(request)
    token = LOAD.begin()
    try:
        return await call_next(request)
    finally:
        log.info("request load", extra={"path": request.url.path} | LOAD.end(token, request.url.path))


def require_token(x_internal_token: Annotated[str | None, Header()] = None) -> None:
    s = _state().settings
    if s.allow_no_token and not s.internal_token:
        return
    if not s.internal_token or not x_internal_token or not hmac.compare_digest(x_internal_token, s.internal_token):
        raise HTTPException(401, "missing or wrong X-Internal-Token")


@app.get("/health")
def health() -> dict:
    st = _state()
    b = st.build
    status = "ok" if b else ("loading" if st.error is None or "no index build" in st.error else "error")
    out = {"status": status, "component": "search", "layer": st.settings.layer, "loaded": b is not None}
    out["build_id"] = b.build_id if b else None
    out["layers"] = sorted(k for k in st.layers if k not in st.remote)
    out["remote_layers"] = sorted(st.remote)
    cold = {k: len(v[0].cold) for k, v in st.layers.items() if k not in st.remote and v[0].cold}
    if cold:  # hot/cold tiers: regions of local layers read from S3
        out["cold_regions"] = cold
    h0 = st.history
    hist_err = getattr(h0, "cold_error", None) if h0 else None
    if st.settings.cold_from_s3 or st.cold_errors or hist_err:  # what the tiers do, and why they do not
        out["cold"] = {"from_s3": st.settings.cold_from_s3, "hot_countries": len(st.hot_countries)} | (
            {"errors": dict(st.cold_errors) | ({"history": hist_err} if hist_err else {})}
            if st.cold_errors or hist_err
            else {}
        )
    h = st.history
    hist: dict[str, Any] | None = None
    if h:
        hist = {"build_id": h.build_id, "years": h.years, "regions": len(h.regions)}
        if st.store_scopes.progress is not None:  # StoreScopes.warm: built / regions / done
            hist["scope_grids"] = dict(st.store_scopes.progress)
    out["history"] = hist
    if h and hist is not None and h.cold:
        hist["cold_regions"] = len(h.cold)
    if st.remote or st.cold or (h and h.cold):
        out["mirror"] = st.mirrors.stats()
    if st.massgis is not None:
        out["massgis"] = dict(st.massgis.status)
    host, cont = memload.host_memory(), memload.container_memory()
    out["memory"] = {"host": host, "container": cont, "load": LOAD.summary(), "fit_64gb": memload.fit_small(host, cont)}
    if st.error and not b:
        out["detail"] = st.error
    return out


@app.post("/v1/search", dependencies=[Depends(require_token)])
def v1_search(req: V1SearchRequest) -> V1SearchResponse | SearchV2Response:
    st = _state()
    if st.build is None or st.scanner is None:
        raise HTTPException(503, "index loading")
    layer = req.layer or st.settings.layer
    t0 = time.perf_counter()
    build, scanner, mirror = _layer(st, layer)
    with st.mirrors.lease() as lease:  # pins what a remote layer's scan reads until it is done
        if req.v2:
            scope = _scope(st, build, mirror, req, lease)
            return _search_v2(st, req, build, scanner, mirror, scope, t0, lease)
        return _search_v1(st, req, build, scanner, mirror, t0, lease)


def _search_v1(
    st: State, req: V1SearchRequest, build: Build, scanner: Scanner, mirror: Mirror | None, t0: float, lease: Lease
) -> V1SearchResponse:
    layer = build.layer
    regions = _regions(build, req.regions)
    q = np.asarray(req.vector, np.float32)
    q /= np.linalg.norm(q)
    p = plan(build, q, regions, req.scan_fraction, req.min_cells)
    fetched = _fetch(st, mirror, build, p, lease=lease)
    ((scores, ids, reg),), scan_stats = scanner.run(p, q[None, :], st.settings.top_cells)
    reg_names = [build.regions[r] for r in reg.tolist()]
    sites = make_sites(
        scores, ids, reg_names, k_sites=req.k_sites, merge_m=req.merge_m, exclude=req.exclude, exclude_m=EXCLUDE_M
    )
    ms = (time.perf_counter() - t0) * 1e3
    stats = SearchStats(
        layer=layer,
        s3_requests=fetched["requests"],
        s3_bytes=fetched["bytes"],
        mode="exact" if p.exact else "clusters",
        regions=[build.regions[r] for r in regions],
        clusters_probed=len(p.clusters),
        cells_scanned=p.cells,
        bytes_read=p.cells * 64 + len(ids) * 8,
        ms=round(ms, 1),
        build_id=build.build_id,
        processes=scan_stats["processes"],
    )
    log.info("search", extra=stats.model_dump(exclude={"regions"}) | {"n_regions": len(regions), "sites": len(sites)})
    return V1SearchResponse(sites=[Site(**s) for s in sites], stats=stats)


def _store_source_keys(manifest: dict) -> list[str]:
    """The layer builds a change store was made from. A store over one build per year lists {year: key}; one over
    several index roots (the 2025 recluster, history/build.py --layer-roots) lists {"roots": [...], "builds": [...]}.
    27 Nov 2026: reading the roots as keys made every change query miss the recluster store."""
    src = manifest.get("sources") or {}
    keys = src["builds"] if isinstance(src.get("builds"), list) else list(src.values())
    return [k for k in keys if isinstance(k, str)] or ["?"]


def _store_years(st: State, req: V1ChangeRequest) -> tuple[int, int] | None:
    """The two years when the change store can answer: same resolution as its source layers, both years in it."""
    h = st.history
    if h is None:
        return None
    (lf, yf), (lt, yt) = (n.split("-") for n in (req.layer_from, req.layer_to))
    if lf != lt or not all(f"/{lf}-" in f"/{k}" for k in _store_source_keys(h.manifest)):
        return None
    if int(yf) in h.years and int(yt) in h.years:
        return int(yf), int(yt)
    return None


@app.post("/v1/change", dependencies=[Depends(require_token)])
def v1_change(req: V1ChangeRequest) -> V1ChangeResponse:
    st = _state()
    if req.layer_from == req.layer_to:
        raise HTTPException(422, "layer_from and layer_to must differ")
    if req.layer_from.split("-")[0] != req.layer_to.split("-")[0]:
        raise HTTPException(422, "layer_from and layer_to must have the same resolution (l40-2018 and l40-2023)")
    t0 = time.perf_counter()
    anchor = req.layer_to if req.direction == "gained" else req.layer_from
    q = np.asarray(req.vector, np.float32)
    q /= np.linalg.norm(q)
    conds = tuple(
        Condition(np.asarray(c.vector, np.float32) / np.linalg.norm(c.vector), c.layer, c.min, c.max)
        for c in req.conditions
    )
    years = _store_years(st, req)
    res: ChangeResult
    if years is not None and st.history is not None:
        with st.mirrors.lease() as lease:  # pins the cold regions' rows fetched from S3 until they are read
            res = _store_change(st, st.history, req, q, years, conds, lease)
        build_ids = (st.history.build_id, st.history.build_id)
    else:
        res, build_ids = _exact_change(st, req, q, conds, anchor)
    return _change_response(st, req, res, build_ids, anchor, t0)


def _store_change(
    st: State,
    hist: HistoryStore,
    req: V1ChangeRequest,
    q: np.ndarray,
    years: tuple[int, int],
    conds: tuple[Condition, ...],
    lease: Lease,
) -> ChangeResult:
    """/v1/change from the change store; its cold regions' rows are fetched from S3 under `lease`."""
    s = st.settings
    try:
        rows = _store_rows(st, hist, req.scope_id, lease) if req.scope_id else None
        return hist.change(
            q,
            *years,
            req.regions,
            direction=req.direction,
            line_from=req.line_from,
            line_to=req.line_to,
            max_rows=req.max_rows or s.history_max_rows,
            top_cells=s.change_top_cells,
            conditions=conds,
            rows=rows,
            rank=req.rank,
            lease=lease,
        )
    except KeyError as e:
        msg = f"unknown region {e.args[0]!r}; use region ids like US-MA, country codes like US, or ALL"
        raise HTTPException(422, msg) from e
    except TooMuchData as e:
        raise HTTPException(422, f"{e}; name fewer regions or lower max_rows") from e
    except CacheFull as e:
        raise _cache_full(e) from e


def _exact_change(
    st: State, req: V1ChangeRequest, q: np.ndarray, conds: tuple[Condition, ...], anchor: str
) -> tuple[ChangeResult, tuple[str, str]]:
    """/v1/change by joining two local layers (EARTHGREP_CHANGE=1; off on the box, which has the store)."""
    s = st.settings
    if not s.change:
        raise HTTPException(
            501, "no change store for these layers and exact change queries are off (EARTHGREP_CHANGE=1)"
        )
    if req.scope_id:
        raise HTTPException(422, "scope_id needs the change store (both years in it, at 40 m)")
    if st.build is None or st.scanner is None:
        raise HTTPException(503, "index loading")
    layers = {}
    for name in (req.layer_from, req.layer_to):
        if name not in st.layers or name in st.remote or name in st.cold:  # sparse mirrors: no per-cell join
            local = sorted(k for k in st.layers if k not in st.remote)
            raise HTTPException(422, f"layer {name!r} is not on local disk; /v1/change needs: {', '.join(local)}")
        build, scanner, _ = st.get_layer(name)
        layers[name] = (build, scanner)
    other = req.layer_from if req.direction == "gained" else req.layer_to
    try:
        res = change_search(
            layers[anchor],
            layers[other][0],
            st.rowidx,
            q,
            req.regions,
            direction=req.direction,
            line_from=req.line_from,
            line_to=req.line_to,
            scan_fraction=req.scan_fraction,
            min_cells=req.min_cells,
            max_cells=s.change_max_cells,
            top_cells=s.change_top_cells,
            conditions=conds,
            rank=req.rank,
        )
    except KeyError as e:
        msg = f"unknown region {e.args[0]!r}; use region ids like US-MA, country codes like US, or ALL"
        raise HTTPException(422, msg) from e
    build_ids = (layers[req.layer_from][0].build_id, layers[req.layer_to][0].build_id)
    return res, build_ids


def _change_response(
    st: State,
    req: V1ChangeRequest,
    res: ChangeResult,
    build_ids: tuple[str, str],
    anchor: str,
    t0: float,
) -> V1ChangeResponse:
    gained = req.direction == "gained"
    key = (res.score_to if gained else res.score_from) if req.rank == "thing" else res.change
    sites = make_sites(
        key,
        res.ids,
        res.regions,
        k_sites=req.k_sites,
        merge_m=req.merge_m,
        exclude=req.exclude,
        exclude_m=EXCLUDE_M,
        layer=anchor,
        best_cells=MAX_BEST_CELLS if req.return_cells else 0,
    )
    at = {int(i): n for n, i in enumerate(res.ids.tolist())}
    out = []
    for site in sites:
        n = at[int(site["site_id"].rsplit(":", 1)[1])]
        best = site.pop("_best", None)
        if best is not None:  # indices into res (the input), best first
            idx = np.asarray(best, np.int64)
            lon, lat, _ = cell_centres(np.asarray(res.ids)[idx])
            site["cells"] = [
                {"cell_id": int(res.ids[i]), "lon": round(float(x), 6), "lat": round(float(y), 6),
                 "score": round(float(res.change[i]), 6)}
                for i, x, y in zip(idx.tolist(), lon, lat, strict=True)
            ]  # fmt: skip
        site.pop("similarity")  # the ranking key; `change` is the score change at the best cell either way
        out.append(
            ChangeSite(
                **site,
                change=round(float(res.change[n]), 6),
                score_from=round(float(res.score_from[n]), 6),
                score_to=round(float(res.score_to[n]), 6),
                conditions=[round(float(x), 6) for x in res.conditions[n]],
            )
        )
    stats = ChangeStats(
        layer_from=req.layer_from,
        layer_to=req.layer_to,
        direction=req.direction,
        ms=round((time.perf_counter() - t0) * 1e3, 1),
        build_ids=build_ids,
        scope_id=req.scope_id,
        **res.stats,
    )
    log.info("change", extra=stats.model_dump(exclude={"regions"}) | {"sites": len(out)})
    return V1ChangeResponse(sites=out, stats=stats)


def _store_rows(st: State, hist: HistoryStore, sid: str, lease: Lease | None = None) -> dict[str, np.ndarray]:
    """The change store's rows inside a stored polygon (made on any layer)."""
    info = _store(st).find(sid)
    if info is None:
        raise HTTPException(422, f"unknown scope_id {sid!r}; POST /v1/scopes again")
    try:
        return st.store_scopes.rows(hist, info["geometry"], info["regions"], lease)
    except ScopeTooBig as e:
        raise HTTPException(422, str(e)) from e


def _layer(st: State, layer: str) -> tuple[Build, Scanner, Mirror | None]:
    try:
        return st.get_layer(layer)
    except KeyError as e:
        known = sorted(set(st.layers) | set(st.remote))
        raise HTTPException(422, f"unknown layer {layer!r}; available: {', '.join(known)}") from e


def _regions(build: Build, names: list[str]) -> list[int]:
    try:
        return build.region_index(names)
    except KeyError as e:
        msg = f"unknown region {e.args[0]!r}; use region ids like US-MA, country codes like US, or ALL"
        raise HTTPException(422, msg) from e


def _cache_full(e: CacheFull) -> HTTPException:
    """503 for a full S3 mirror; Retry-After only when running queries pin it (transient: the agent retries a 503
    with Retry-After once), never at the disk's free-space floor or past the cap, where a retry does not help."""
    headers = {"Retry-After": str(e.retry_after)} if e.reason == "pinned" and e.retry_after else None
    return HTTPException(503, str(e), headers=headers)


def _fetch(
    st: State,
    mirror: Mirror | None,
    build: Build,
    p: Plan,
    scope: scanv2.Scope | None = None,
    lease: Lease | None = None,
) -> dict:
    """Download what a scan of the plan reads from a remote layer (with a masked scope only its cells); `lease` keeps
    it on disk until the request is done. 422 past EARTHGREP_MAX_FETCH_GB, 503 if the mirror cache is full."""
    if mirror is None:
        return {"requests": 0, "bytes": 0}
    try:
        return mirror.fetch(build, p, max_bytes=int(st.settings.max_fetch_gb * 1e9), scope=scope, lease=lease)
    except TooMuchData as e:
        raise HTTPException(422, f"{e}; name fewer regions or lower scan_fraction") from e
    except CacheFull as e:
        raise _cache_full(e) from e


def _fetch_pages(st: State, mirror: Mirror, build: Build, pages: dict[int, np.ndarray], lease: Lease) -> dict:
    """Download these pages ({region index: page numbers}, e.g. a sample's rows) of a layer read from S3, like
    _fetch."""
    try:
        return mirror.fetch_pages(build, pages, max_bytes=int(st.settings.max_fetch_gb * 1e9), lease=lease)
    except TooMuchData as e:
        raise HTTPException(422, f"{e}; name fewer regions or a smaller sample") from e
    except CacheFull as e:
        raise _cache_full(e) from e


def _fetch_ids(st: State, mirror: Mirror, build: Build, regions: list[int], lease: Lease) -> dict:
    """The cell ids of a remote layer's regions, to make a polygon mask there."""
    try:
        return mirror.fetch_ids(build, regions, max_bytes=int(st.settings.max_fetch_gb * 1e9), lease=lease)
    except TooMuchData as e:
        raise HTTPException(422, f"{e}; a smaller polygon or a layer on local disk") from e
    except CacheFull as e:
        raise _cache_full(e) from e


def v2_top(s: SearchSettings, k_sites: int) -> int:
    """Best cells a v2 scan keeps: 200 per place asked for (20,000 at the default 100, as MS2), at most the cap."""
    return min(s.v2_top_cells, max(s.top_cells, 200 * k_sites))


def _store(st: State) -> ScopeStore:
    if st.scopes is None:
        raise HTTPException(501, "scope masks are off on this box (EARTHGREP_SCOPES=1 turns them on)")
    return st.scopes


def _extents(st: State, build: Build) -> Build:
    """The local layer whose region extents say which of the build's cold regions (all of a remote layer's) a polygon
    touches: one that holds them on disk, of the same resolution first (the default layer first), else any such
    layer (the 320 m layers keep every region on disk), else the default layer."""
    level = build.layer.split("-")[0] + "-"
    hot = sorted(
        k for k in st.layers if k not in st.remote and k != build.layer and not st.layers[k][0].cold & build.cold
    )
    same = [k for k in hot if k.startswith(level)]
    if same:
        return st.layers[st.settings.layer if st.settings.layer in same else same[-1]][0]
    return st.layers[hot[-1] if hot else st.settings.layer][0]


def _make_scope(st: State, build: Build, mirror: Mirror | None, geometry: dict, name: str | None, lease: Lease) -> dict:
    """POST /v1/scopes on any layer: a remote one fetches the touched regions' cell ids first."""
    store = _store(st)
    try:
        if not build.cold or mirror is None:
            return store.create(build, geometry, name)
        return store.create(
            build, geometry, name, extents=_extents(st, build),
            prepare=lambda regions: _fetch_ids(st, mirror, build, regions, lease),
        )  # fmt: skip
    except ScopeTooBig as e:
        raise HTTPException(422, str(e)) from e
    except (ValueError, TypeError, AttributeError) as e:  # shapely / GeoJSON errors
        raise HTTPException(422, f"invalid polygon: {e}") from e


def _scope(st: State, build: Build, mirror: Mirror | None, req: Where, lease: Lease) -> scanv2.Scope:
    """The request's scope: its stored polygon mask (scope_id), else its regions. A scope_id stored for another
    layer (POST /v1/scopes on l40-2025, a search on l40-2019) gets the same polygon's mask on this layer."""
    if not req.scope_id:
        return scanv2.region_scope(build, _regions(build, req.regions))
    store = _store(st)
    got = store.get(build, req.scope_id)
    if got is None:
        info = store.find(req.scope_id)
        if info is None or info.get("layer") == build.layer:
            raise HTTPException(422, f"unknown scope_id {req.scope_id!r} for {build.layer}; POST /v1/scopes again")
        made = _make_scope(st, build, mirror, info["geometry"], info.get("name"), lease)
        got = store.get(build, made["scope_id"])
        if got is None:
            raise HTTPException(500, f"scope {made['scope_id']} was made but cannot be read")
        return dataclasses.replace(got[1], scope_id=req.scope_id)
    return got[1]


def _search_v2(
    st: State,
    req: V1SearchRequest,
    build: Build,
    scanner: Scanner,
    mirror: Mirror | None,
    scope: scanv2.Scope,
    t0: float,
    lease: Lease,
) -> SearchV2Response:
    """v2 body (P16/P17/P21): the scan rule over the scope, up to 500 places, best <= 10 cells per place."""
    s = st.settings
    cells = scanv2.budget(req.scan_rule, scope.cells, s.scan_n_cells, req.scan_fraction, req.min_cells)
    q = np.asarray(req.vector, np.float32)
    q /= np.linalg.norm(q)
    if mirror:
        _fetch(st, mirror, build, scanv2.plan_scope(build, q, scope, cells), scope, lease)
    res = scanv2.find_sites(
        build, scanner, scope, q, cells=cells, k_sites=req.k_sites, top=v2_top(s, req.k_sites), merge_m=req.merge_m,
        exclude=req.exclude, exclude_m=EXCLUDE_M, return_cells=req.return_cells, cell_vectors=req.cell_vectors,
        cache=st.cells,
    )  # fmt: skip
    stats = res.stats | {
        "layer": build.layer,
        "scan_rule": req.scan_rule,
        "regions": [build.regions[r] for r in scope.regions],
        "scope_id": scope.scope_id,
        "ms": round((time.perf_counter() - t0) * 1e3, 1),
        "build_id": build.build_id,
        "s3_requests": lease.requests,  # every fetch of the request (a new mask's ids too)
        "s3_bytes": lease.bytes,
        "cold_regions": [build.regions[r] for r in scope.regions if build.regions[r] in build.cold],
    }
    log.info("search v2", extra={k: v for k, v in stats.items() if k != "regions"} | {"sites": len(res.sites)})
    return SearchV2Response.model_validate({"sites": res.sites, "stats": stats})


@app.post("/v1/vectors", dependencies=[Depends(require_token)])
def v1_vectors(req: V1VectorsRequest) -> V1VectorsResponse:
    st = _state()
    if not req.points and not req.polygons:
        raise HTTPException(422, "give at least one point or polygon")
    t0 = time.perf_counter()
    layer = req.layer or st.settings.layer
    vectors = st.reader(layer)
    before = dict(vectors.blocks.stats)
    items = vectors.vectors(
        [p.model_dump() for p in req.points], [p.model_dump() for p in req.polygons], req.max_cells_per_polygon
    )
    if req.return_cells:  # v2 (P17): each item's cells closest to its mean, kept on the box for LR
        per_item = sample.example_cells(
            vectors, [p.model_dump() for p in req.points], [p.model_dump() for p in req.polygons],
            req.max_cells_per_polygon, req.cells_per_item,
        )  # fmt: skip
        for item, (ids, vecs, close) in zip(items, per_item, strict=True):
            st.cells.put(layer, ids, vecs)
            item["cells"] = sample.cell_dicts(ids, vecs, close, with_vectors=req.cell_vectors)
    after = vectors.blocks.stats
    stats = {k: round(after[k] - before[k], 3) for k in after} | {"ms": round((time.perf_counter() - t0) * 1e3, 1)}
    log.info("vectors", extra=stats | {"points": len(req.points), "polygons": len(req.polygons)})
    return V1VectorsResponse(items=[VectorItem(**i) for i in items], layer=layer, stats=stats)


# ---- MassGIS aerial photos on the NVMe (the Massachusetts agent's massgis_look) ----


@app.get("/v1/massgis", dependencies=[Depends(require_token)])
def v1_massgis() -> dict[str, Any]:
    """The flight years whose photos are on this box, and each set's state."""
    m = _state().massgis
    if m is None:
        raise HTTPException(404, "MassGIS photos are not on this box (EARTHGREP_MASSGIS_DIR)")
    return {"years": m.years(), "sets": dict(m.status)}


@app.post("/v1/massgis/chip", dependencies=[Depends(require_token)])
def v1_massgis_chip(req: MassgisChipRequest) -> MassgisChipResponse:
    """A JPEG of the size_m square around a point from one flight year. 404: that year is not on the box (yet), or
    no tile covers the point; the agent then uses MassGIS's web tiles."""
    m = _state().massgis
    if m is None:
        raise HTTPException(404, "MassGIS photos are not on this box (EARTHGREP_MASSGIS_DIR)")
    t0 = time.perf_counter()
    got = m.chip(req.lon, req.lat, req.year, req.size_m, req.px)
    if got is None:
        raise HTTPException(404, f"no MassGIS {req.year} photo at this point on this box")
    ms = round((time.perf_counter() - t0) * 1e3, 1)
    log.info("massgis chip", extra={"year": req.year, "size_m": req.size_m, "tiles": len(got["tiles"]), "ms": ms})
    jpeg = got.pop("jpeg")
    return MassgisChipResponse(jpeg_b64=base64.b64encode(jpeg).decode(), **got)


# ---- v2 (contract P07, earthgrep.search_v2): models fixed, endpoints answer 501 until agents 3 and 4 build them ----


def _not_built(what: str) -> HTTPException:
    return HTTPException(501, f"{what} is not built yet (search agent v2)")


@app.post("/v1/sample", dependencies=[Depends(require_token)])
def v1_sample(req: SampleRequest) -> SampleResponse:
    """P18: random cells of a scope (LR background); the same seed and scope give the same cells."""
    st = _state()
    if st.build is None:
        raise HTTPException(503, "index loading")
    t0 = time.perf_counter()
    build, _, mirror = _layer(st, req.layer or st.settings.layer)
    with st.mirrors.lease() as lease:
        scope = _scope(st, build, mirror, req, lease)
        if mirror:
            _fetch_pages(st, mirror, build, sample.sample_pages(build, scope, req.n, req.seed), lease)
        ids, vecs = sample.read_sample(build, scope, req.n, req.seed, req.exclude, req.exclude_m)
    st.cells.put(build.layer, ids, vecs)
    cells = sample.cell_dicts(ids, vecs, None, with_vectors=req.return_vectors)
    ms = round((time.perf_counter() - t0) * 1e3, 1)
    log.info("sample", extra={"layer": build.layer, "n": req.n, "cells": len(cells), "ms": ms})
    return SampleResponse(cells=[Cell(**c) for c in cells], cells_in_scope=scope.cells, ms=ms)


@app.post("/v1/scopes", dependencies=[Depends(require_token)])
def v1_create_scope(req: ScopeCreate) -> ScopeInfo:
    """P20: store a polygon as a mask of the layer's cells (idempotent: the same polygon gives the same scope_id)."""
    st = _state()
    if st.build is None:
        raise HTTPException(503, "index loading")
    t0 = time.perf_counter()
    build, _, mirror = _layer(st, req.layer or st.settings.layer)
    with st.mirrors.lease() as lease:
        info = _make_scope(st, build, mirror, req.geometry, req.name, lease)
    ms = round((time.perf_counter() - t0) * 1e3, 1)
    log.info("scope", extra={k: info[k] for k in ("scope_id", "layer", "cells", "area_km2")} | {"ms": ms})
    return ScopeInfo.model_validate({k: v for k, v in info.items() if k != "geometry"})


@app.get("/v1/scopes/{scope_id}", dependencies=[Depends(require_token)])
def v1_get_scope(scope_id: str, layer: str | None = None) -> ScopeInfo:
    st = _state()
    if st.build is None:
        raise HTTPException(503, "index loading")
    build, _, _ = _layer(st, layer or st.settings.layer)
    got = _store(st).get(build, scope_id)
    if got is None:
        raise HTTPException(404, f"unknown scope_id {scope_id!r} for {build.layer}; POST /v1/scopes again")
    return ScopeInfo.model_validate({k: v for k, v in got[0].items() if k != "geometry"})


@app.post("/v1/lr", dependencies=[Depends(require_token)])
async def v1_lr(req: LrRequest, request: Request) -> LrResponse:
    """Fit the anchored LR on the labelled cells + background, scan the scope with it (P35, earthgrep_search.lr_scan).
    Done within LR_DEADLINE_S of arrival (the scan shrinks to fit); stops between phases when the client goes away,
    and always frees its slot. 422: too few yes places; 503: index loading or both LR slots busy; 499: client gone."""
    t_start = time.perf_counter()
    cancel = threading.Event()

    async def watch() -> None:
        while not cancel.is_set():
            if await request.is_disconnected():
                cancel.set()
                return
            await asyncio.sleep(LR_DISCONNECT_POLL_S)

    watcher = asyncio.create_task(watch())
    try:
        return await run_in_threadpool(_lr, req, t_start, cancel)
    finally:
        cancel.set()
        watcher.cancel()


def _lr(req: LrRequest, t_start: float, cancel: threading.Event) -> LrResponse:
    st = _state()
    if st.build is None or st.scanner is None:
        raise HTTPException(503, "index loading")
    s = st.settings
    layer = req.layer or s.layer
    build, scanner, mirror = _layer(st, layer)
    with st.mirrors.lease() as lease:  # held over every fetch and scan of the LR rounds
        return _lr_scan(st, req, build, scanner, mirror, lease, t_start, cancel)


def _lr_scan(
    st: State,
    req: LrRequest,
    build: Build,
    scanner: Scanner,
    mirror: Mirror | None,
    lease: Lease,
    t_start: float,
    cancel: threading.Event,
) -> LrResponse:
    s = st.settings
    layer = build.layer
    scope = _scope(st, build, mirror, req, lease)
    box = lr_scan.BoxAdapter(
        build,
        scanner,
        scope,
        lookup=lambda ids: lookup_cells(st, layer, ids),
        top=v2_top(s, req.k_sites),
        exclude_m=EXCLUDE_M,
        fetch=(lambda p: _fetch(st, mirror, build, p, scope, lease)) if mirror else None,
        fetch_pages=(lambda pg: _fetch_pages(st, mirror, build, pg, lease)) if mirror else None,
        cache=st.cells,
    )
    try:
        return lr_scan.run_lr(req, box, s.scan_n_cells, t_start=t_start, cancel=cancel)
    except lr.LrError as e:
        raise HTTPException(422, str(e)) from e
    except lr_scan.LrBusy as e:
        raise HTTPException(503, str(e)) from e
    except lr_scan.LrCancelled as e:
        log.info("lr cancelled", extra={"reason": str(e)})
        raise HTTPException(499, str(e)) from e


@app.post("/search")
def search(req: SearchRequest) -> SearchResponse:
    raise HTTPException(501, "use POST /v1/search (docs/ms2/agent-contracts.md)")
