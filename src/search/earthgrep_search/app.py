"""Search service on eg-core (port 9200 behind the search gate): /v1/search, /v1/change and /v1/vectors.

Contract: docs/ms2/agent-contracts.md, "Vector space" and "Search service". Design and measurements:
docs/ms2/search.md.

- GET  /health      {status: ok | loading | error, component, layer, build_id, loaded, layers, remote_layers}; always
                    HTTP 200 (compose health checks and the api's probe only look at the status code).
- POST /v1/search   query vector -> sites, over the clustered region shards (earthgrep_search.index, .sites). `layer`
                    picks year and resolution (l40-2025, l320-2017, ...): layers on local disk are loaded at start-up,
                    layers only in EARTHGREP_STORE are read from S3 on demand (earthgrep_search.remote).
- POST /v1/change   query vector + two layers -> sites that became (or stopped being) like the query between them
                    (earthgrep_search.change). Both layers must be on local disk.
- POST /v1/vectors  points / polygons -> vectors from the source COGs (earthgrep_search.vectors).
- POST /search      the old MS1 stub, still 501 (scripts/smoke.sh checks the api's proxy against it).

Every /v1 route needs `X-Internal-Token: $SEARCH_INTERNAL_TOKEN` (401 otherwise); the nginx gate in front checks it
too. /health is open: it is published only on 127.0.0.1 and, through the gate, behind the same token.
The index loads in a background thread at start-up (and retries while /mnt/index is still being copied); /v1/search
answers 503 until it is loaded.
"""

import hmac
import math
import os
import threading
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

import numpy as np
from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator

from earthgrep.runlog import get_logger
from earthgrep.schemas import SearchRequest, SearchResponse
from earthgrep_search.change import Condition, RowIndex, change_search
from earthgrep_search.index import Build, Scanner, load_build, plan, resolve_build_dir
from earthgrep_search.remote import LAYER_RE, Mirror, TooMuchData, newest_builds, open_store
from earthgrep_search.settings import SearchSettings
from earthgrep_search.sites import make_sites
from earthgrep_search.vectors import VectorReader

LAYER = "l40-2024"
EXCLUDE_M = 200.0  # sites with a cell this close to an `exclude` point are dropped ("~200 m" in the contract)

log = get_logger("search")


# ---- request / response models (docs/ms2/agent-contracts.md) ----


class V1SearchRequest(BaseModel):
    vector: list[float] = Field(min_length=64, max_length=64)
    regions: list[str] = Field(default_factory=lambda: ["US"], min_length=1, max_length=60)
    layer: str | None = Field(None, pattern=LAYER_RE.pattern)  # None = the service's default layer
    k_sites: int = Field(100, ge=1, le=100)
    scan_fraction: float = Field(0.004, gt=0, le=1)
    min_cells: int = Field(655_360, ge=0)
    exclude: list[tuple[float, float]] = Field(default_factory=list, max_length=500)
    merge_m: float = Field(120, ge=0, le=2000)

    @field_validator("vector")
    @classmethod
    def _finite_nonzero(cls, v: list[float]) -> list[float]:
        return finite_nonzero(v)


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
    k_sites: int = Field(100, ge=1, le=100)
    scan_fraction: float = Field(0.1, gt=0, le=1)  # of the anchor layer (10 %: plan §4, measured on New England)
    min_cells: int = Field(655_360, ge=0)
    exclude: list[tuple[float, float]] = Field(default_factory=list, max_length=500)
    merge_m: float = Field(120, ge=0, le=2000)
    conditions: list[ChangeCondition] = Field(default_factory=list, max_length=4)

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


class ChangeStats(BaseModel):
    layer_from: str
    layer_to: str
    direction: Literal["gained", "lost"]
    mode: Literal["clusters", "exact"]
    regions: list[str]
    clusters_probed: int
    cells_scanned: int
    candidates: int  # anchor-layer cells above their line
    capped: bool  # candidates hit EARTHGREP_CHANGE_MAX_CELLS (raise the line or name fewer regions)
    joined: int  # candidates found in the other layer
    below_line: int  # ... and below its line
    kept: int  # ... and meeting every condition
    scan_ms: float
    join_ms: float
    ms: float
    build_ids: tuple[str, str]
    processes: int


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


class VectorItem(BaseModel):
    id: str | int
    lon: float
    lat: float
    n_cells: int
    vector: list[float] | None
    valid: bool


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
        self.layer_lock = threading.Lock()
        self.error: str | None = None
        self.readers: dict[str, VectorReader] = {}
        self.readers_lock = threading.Lock()
        self.vectors = self.reader(settings.layer)
        self.rowidx = RowIndex(settings.cache_root / "rowidx")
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
                )
            return self.readers[layer]

    def load(self) -> None:
        """Load the build (retrying while it is missing), start and warm the scan processes."""
        s = self.settings
        while not self.stop.is_set():
            try:
                path = resolve_build_dir(s.index_root, s.layer, s.index_build)
                t0 = time.time()
                build = load_build(path, s.layer)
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
                return
            except FileNotFoundError as e:
                self.error = str(e)
            except Exception as e:  # a broken build: report it on /health, keep retrying (a new copy may land)
                self.error = repr(e)
                log.error("index load failed", extra={"error": repr(e)})
            self.stop.wait(10)

    def load_other_layers(self) -> None:
        """Every other layer on local disk (sharing the default layer's scan processes), then the store's listing."""
        s, root = self.settings, self.settings.index_root
        for d in sorted(root.iterdir()) if root.is_dir() else []:
            if d.name == s.layer or not LAYER_RE.match(d.name):
                continue
            try:
                self.layers[d.name] = self._open(load_build(resolve_build_dir(root, d.name), d.name))
                log.info("layer loaded", extra={"layer": d.name, "build_id": self.layers[d.name][0].build_id})
            except Exception as e:  # one broken layer must not take the others down
                log.error("layer load failed", extra={"layer": d.name, "error": repr(e)})
        try:
            store = open_store(s.store)
            if store is not None:
                for layer, build_id in newest_builds(store).items():
                    if layer not in self.layers:
                        self.remote[layer] = Mirror(store, s.mirror_root, layer, build_id, threads=s.fetch_threads)
                log.info("remote layers", extra={"store": s.store, "layers": sorted(self.remote)})
        except Exception as e:  # searches on local layers still work
            log.error("store listing failed", extra={"store": s.store, "error": repr(e)})

    def _open(self, build: Build) -> tuple[Build, Scanner]:
        if self.scanner is None:
            raise RuntimeError("default layer not loaded")
        sc = self.scanner
        return build, Scanner(build, sc.processes, sc.chunk_rows, pool=sc.pool)

    def get_layer(self, layer: str) -> tuple[Build, Scanner, Mirror | None]:
        """A loaded layer; a remote one is materialized on first use. KeyError if neither exists."""
        if layer in self.layers and layer not in self.remote:
            return (*self.layers[layer], None)
        mirror = self.remote[layer]
        with self.layer_lock:
            if layer not in self.layers:
                path = mirror.materialize()
                self.layers[layer] = self._open(load_build(path, layer))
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
    if settings.prefetch_tile_index:
        threading.Thread(target=state.prefetch_tiles, name="tile-index", daemon=True).start()
    yield
    state.stop.set()
    if state.scanner:
        state.scanner.close()


app = FastAPI(title="earthgrep-search", version="0.2.0", lifespan=lifespan)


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
    if st.error and not b:
        out["detail"] = st.error
    return out


@app.post("/v1/search", dependencies=[Depends(require_token)])
def v1_search(req: V1SearchRequest) -> V1SearchResponse:
    st = _state()
    if st.build is None or st.scanner is None:
        raise HTTPException(503, "index loading")
    layer = req.layer or st.settings.layer
    t0 = time.perf_counter()
    try:
        build, scanner, mirror = st.get_layer(layer)
    except KeyError as e:
        known = sorted(set(st.layers) | set(st.remote))
        raise HTTPException(422, f"unknown layer {layer!r}; available: {', '.join(known)}") from e
    try:
        regions = build.region_index(req.regions)
    except KeyError as e:
        msg = f"unknown region {e.args[0]!r}; use region ids like US-MA, country codes like US, or ALL"
        raise HTTPException(422, msg) from e
    q = np.asarray(req.vector, np.float32)
    q /= np.linalg.norm(q)
    p = plan(build, q, regions, req.scan_fraction, req.min_cells)
    try:
        cap = int(st.settings.max_fetch_gb * 1e9)
        fetched = mirror.fetch(build, p, max_bytes=cap) if mirror else {"requests": 0, "bytes": 0}
    except TooMuchData as e:
        raise HTTPException(422, f"{e}; name fewer regions or lower scan_fraction") from e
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


@app.post("/v1/change", dependencies=[Depends(require_token)])
def v1_change(req: V1ChangeRequest) -> V1ChangeResponse:
    st = _state()
    if st.build is None or st.scanner is None:
        raise HTTPException(503, "index loading")
    if req.layer_from == req.layer_to:
        raise HTTPException(422, "layer_from and layer_to must differ")
    if req.layer_from.split("-")[0] != req.layer_to.split("-")[0]:
        raise HTTPException(422, "layer_from and layer_to must have the same resolution (l40-2018 and l40-2023)")
    t0 = time.perf_counter()
    layers = {}
    for name in (req.layer_from, req.layer_to):
        if name not in st.layers or name in st.remote:  # remote layers are sparse mirrors: no per-cell join
            local = sorted(k for k in st.layers if k not in st.remote)
            raise HTTPException(422, f"layer {name!r} is not on local disk; /v1/change needs: {', '.join(local)}")
        build, scanner, _ = st.get_layer(name)
        layers[name] = (build, scanner)
    anchor, other = (req.layer_to, req.layer_from) if req.direction == "gained" else (req.layer_from, req.layer_to)
    q = np.asarray(req.vector, np.float32)
    q /= np.linalg.norm(q)
    conds = tuple(
        Condition(np.asarray(c.vector, np.float32) / np.linalg.norm(c.vector), c.layer, c.min, c.max)
        for c in req.conditions
    )
    s = st.settings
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
        )
    except KeyError as e:
        msg = f"unknown region {e.args[0]!r}; use region ids like US-MA, country codes like US, or ALL"
        raise HTTPException(422, msg) from e
    sites = make_sites(
        res.change,
        res.ids,
        res.regions,
        k_sites=req.k_sites,
        merge_m=req.merge_m,
        exclude=req.exclude,
        exclude_m=EXCLUDE_M,
        layer=anchor,
    )
    at = {int(i): n for n, i in enumerate(res.ids.tolist())}
    out = []
    for site in sites:
        n = at[int(site["site_id"].rsplit(":", 1)[1])]
        change = site.pop("similarity")
        out.append(
            ChangeSite(
                **site,
                change=change,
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
        build_ids=(layers[req.layer_from][0].build_id, layers[req.layer_to][0].build_id),
        **res.stats,
    )
    log.info("change", extra=stats.model_dump(exclude={"regions"}) | {"sites": len(out)})
    return V1ChangeResponse(sites=out, stats=stats)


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
    after = vectors.blocks.stats
    stats = {k: round(after[k] - before[k], 3) for k in after} | {"ms": round((time.perf_counter() - t0) * 1e3, 1)}
    log.info("vectors", extra=stats | {"points": len(req.points), "polygons": len(req.polygons)})
    return V1VectorsResponse(items=[VectorItem(**i) for i in items], layer=layer, stats=stats)


@app.post("/search")
def search(req: SearchRequest) -> SearchResponse:
    raise HTTPException(501, "use POST /v1/search (docs/ms2/agent-contracts.md)")
