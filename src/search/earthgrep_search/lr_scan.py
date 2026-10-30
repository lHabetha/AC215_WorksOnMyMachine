"""POST /v1/lr on the search box (P35; 01-final-proposal "LR: the first version"; models in earthgrep.search_v2).

One call: read the training cells on the box, fit the anchored LR (earthgrep.lr), scan the scope with the LR rule
(max(base, min(4 % of the scope's cells, 400 M))) reading clusters best-first by centroid score plus every cluster
that holds a yes cell, merge cells into places, return the top places and the 65-number direction. The model is not
kept. At most LR_MAX_CONCURRENT_SCANS run at once, so other searches keep going.

The box work goes through `LrBox`; `BoxAdapter` implements it with the search service's own pieces: cell lookup
(cellcache.lookup_cells: the cache, then the COGs), the background sampler of /v1/sample (sample.read_sample) and
the v2 scan (scanv2.find_sites). Layers read from S3 fetch the clusters a sample or scan needs first.
"""

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np

from earthgrep import lr
from earthgrep.aef import MASKED, decode
from earthgrep.agent_schemas import LR_MAX_CONCURRENT_SCANS, SCAN_N_CELLS
from earthgrep.runlog import get_logger
from earthgrep.search_v2 import LrFit, LrRequest, LrResponse, LrTimings, ScanRule, ScanStats, SiteV2, scan_cells
from earthgrep_search import sample, scanv2
from earthgrep_search.index import Build, Plan, Scanner
from earthgrep_search.sites import cell_centres

log = get_logger("search.lr")

LR_QUEUE_WAIT_S = 30.0  # a third LR call waits this long for a slot, then gets LrBusy (HTTP 503)
_SLOTS = threading.BoundedSemaphore(LR_MAX_CONCURRENT_SCANS)


_READS = ThreadPoolExecutor(LR_MAX_CONCURRENT_SCANS, thread_name_prefix="lr-sample")


def _timed_sample(box: LrBox, n: int, seed: int) -> tuple[np.ndarray, np.ndarray, float]:
    t = time.perf_counter()
    ids, vecs = box.sample(n, seed)
    return ids, vecs, time.perf_counter() - t


class LrBusy(RuntimeError):
    """Every LR slot stayed taken for LR_QUEUE_WAIT_S."""


class LrBox(Protocol):
    """What the LR endpoint needs from the search box, for one request's layer and scope."""

    @property
    def centroids(self) -> np.ndarray:
        """float32 [k, 64] of the layer's build."""
        ...

    @property
    def scope_cells(self) -> int:
        """Cells in the request's scope (regions or mask)."""
        ...

    def lookup_cells(self, cell_ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """int8 [n, 64] stored vectors and found bool [n]."""
        ...

    def sample(self, n: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
        """n random scope cells, the same for the same seed: (cell ids uint64 [n], int8 vectors [n, 64])."""
        ...

    def find_sites(
        self, q: np.ndarray, *, cells: int, score_offset: float, extra_clusters: np.ndarray, req: LrRequest
    ) -> tuple[list[dict[str, Any]], ScanStats]:
        """Scan `cells` cells best-first by centroid . q plus extra_clusters; cell score = x . q + score_offset."""
        ...


def _train_places(req: LrRequest, box: LrBox) -> tuple[list[lr.TrainPlace], np.ndarray]:
    """LabelledPlaces -> TrainPlaces with their vectors and lon/lat (cells the box cannot find are left out).
    Also returns the yes cells' vectors (their clusters are always scanned)."""
    ids = np.array([c for p in req.places for c in p.cell_ids], dtype=np.uint64)
    raw, found = box.lookup_cells(ids)
    found &= raw[:, 0] != MASKED
    vec = decode(raw)
    lon, lat = np.zeros(len(ids)), np.zeros(len(ids))
    lon[found], lat[found], _ = cell_centres(ids[found])
    out, yes, i = [], [], 0
    for p in req.places:
        sl = slice(i, i + len(p.cell_ids))
        i += len(p.cell_ids)
        keep = found[sl]
        if not keep.any():
            continue
        cells = vec[sl][keep]
        ll = np.column_stack([lon[sl][keep], lat[sl][keep]])
        out.append(lr.TrainPlace(cells, p.y * p.weight, ll, "checked", False, p.place_id))
        if p.y == 1:
            yes.append(cells)
    return out, np.concatenate(yes) if yes else np.empty((0, 64), np.float32)


def run_lr(req: LrRequest, box: LrBox, scan_n: int = SCAN_N_CELLS) -> LrResponse:
    """Fit and scan in one LR slot. Raises LrBusy, or lr.LrError when the training set has too few yes places."""
    t_wait = time.perf_counter()
    if not _SLOTS.acquire(timeout=LR_QUEUE_WAIT_S):
        raise LrBusy(f"{LR_MAX_CONCURRENT_SCANS} LR scans are running; try again shortly")
    try:
        t0 = time.perf_counter()
        bg = req.background
        # the background sample (random reads over the whole scope) runs while the training cells are looked up
        bg_future = _READS.submit(_timed_sample, box, bg.n, bg.seed) if bg.n else None
        places, yes_vec = _train_places(req, box)
        t_lookup = time.perf_counter()
        if bg_future is not None:
            bg_ids, bg_raw, sample_s = bg_future.result()
        else:
            bg_ids, bg_raw, sample_s = np.empty(0, np.uint64), np.empty((0, 64), np.int8), 0.0
        ok = bg_raw[:, 0] != MASKED
        bg_lon, bg_lat, _ = cell_centres(bg_ids[ok])
        t_read = time.perf_counter()
        ts = lr.build_training_set(
            places,
            decode(bg_raw[ok]),
            np.column_stack([bg_lon, bg_lat]),
            exclude_m=bg.exclude_m,
            background_weight=bg.weight_total,
        )
        reg = req.regularization
        c = reg.c if reg.c is not None else (None if reg.cv else lr.DEFAULT_C)
        model = lr.fit_training_set(ts, np.asarray(req.anchor), c=c, seed=bg.seed)
        t_fit = time.perf_counter()
        extra = np.unique(np.argmax(yes_vec @ box.centroids.T, axis=1)) if len(yes_vec) else np.empty(0, np.int64)
        cells = scan_cells(ScanRule.lr, box.scope_cells, scan_n)
        sites, stats = box.find_sites(
            model.weights.astype(np.float32), cells=cells, score_offset=model.b, extra_clusters=extra, req=req
        )
        t_scan = time.perf_counter()
    finally:
        _SLOTS.release()
    ms = {
        "read_ms": (t_read - t0) * 1e3,
        "fit_ms": (t_fit - t_read) * 1e3,
        "scan_ms": (t_scan - t_fit) * 1e3,
        "total_ms": (t_scan - t_wait) * 1e3,
        "lookup_ms": (t_lookup - t0) * 1e3,  # training cells (cell cache, then COGs)
        "sample_ms": sample_s * 1e3,  # background (in parallel with the lookup)
    }
    fit = LrFit(
        gamma=model.gamma,
        b=model.b,
        c=model.c,
        positives=model.positives,
        negatives=model.negatives,
        background=model.background,
        cv_auc=model.cv_auc,
        thin_negatives=model.thin_negatives,
        warnings=model.warnings,
    )
    log.info(
        "lr",
        extra={k: round(v, 1) for k, v in ms.items()}
        | {"positives": fit.positives, "negatives": fit.negatives, "background": fit.background, "c": fit.c}
        | {"scope_cells": box.scope_cells, "cells_scanned": stats.cells_scanned, "extra_clusters": len(extra)}
        | {"sites": len(sites), "thin_negatives": model.thin_negatives},
    )
    return LrResponse(
        sites=[SiteV2(**s) for s in sites],
        direction=model.direction,
        fit=fit,
        stats=stats,
        timings=LrTimings(**{k: round(v, 1) for k, v in ms.items()}),
    )


# ---- the box adapter over the search service's v2 pieces ----

BACKGROUND_CACHE = 64  # background samples kept (about 1.4 MB each at 20,000 cells): one per recent search
_BACKGROUND: OrderedDict[tuple, tuple[np.ndarray, np.ndarray]] = OrderedDict()
_BG_LOCK = threading.Lock()

Lookup = Callable[[np.ndarray], tuple[np.ndarray, np.ndarray]]


@dataclass
class BoxAdapter:
    """LrBox over one layer's build and scanner and a scope."""

    build: Build
    scanner: Scanner
    scope: scanv2.Scope
    lookup: Lookup  # cell ids -> (int8 vectors, found): cellcache.lookup_cells for the layer
    top: int  # best cells kept (app.v2_top)
    exclude_m: float = 200.0
    fetch: Callable[[Plan], object] | None = None  # a layer read from S3: fetch a plan's clusters first
    cache: scanv2.CellSink | None = None  # result cells go here, for the next round's lookups

    @property
    def centroids(self) -> np.ndarray:
        return self.build.centroids

    @property
    def scope_cells(self) -> int:
        return self.scope.cells

    def lookup_cells(self, cell_ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        return self.lookup(cell_ids)

    def sample(self, n: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
        """The search's background: the same seed every round, so it is read once and kept (BACKGROUND_CACHE)."""
        key = (self.build.build_id, tuple(self.scope.regions), self.scope.scope_id, n, seed)
        with _BG_LOCK:
            hit = _BACKGROUND.get(key)
            if hit is not None:
                _BACKGROUND.move_to_end(key)
                return hit
        if self.fetch is not None:
            self.fetch(sample.sample_plan(self.scope, n, seed))
        got = sample.read_sample(self.build, self.scope, n, seed, [], 0.0)  # the yes exclusion is earthgrep.lr's
        with _BG_LOCK:
            _BACKGROUND[key] = got
            while len(_BACKGROUND) > BACKGROUND_CACHE:
                _BACKGROUND.popitem(last=False)
        return got

    def find_sites(
        self, q: np.ndarray, *, cells: int, score_offset: float, extra_clusters: np.ndarray, req: LrRequest
    ) -> tuple[list[dict[str, Any]], ScanStats]:
        t0 = time.perf_counter()
        extra = extra_clusters.tolist()
        if self.fetch is not None:
            self.fetch(scanv2.plan_scope(self.build, q, self.scope, cells, extra))
        res = scanv2.find_sites(
            self.build, self.scanner, self.scope, q, cells=cells, k_sites=req.k_sites, top=self.top,
            merge_m=req.merge_m, exclude=req.exclude, exclude_m=self.exclude_m, return_cells=req.return_cells,
            extra_clusters=extra, score_offset=score_offset, cache=self.cache,
        )  # fmt: skip
        stats = res.stats | {
            "layer": self.build.layer,
            "scan_rule": ScanRule.lr,
            "regions": [self.build.regions[r] for r in self.scope.regions],
            "scope_id": self.scope.scope_id,
            "ms": round((time.perf_counter() - t0) * 1e3, 1),
            "build_id": self.build.build_id,
        }
        return res.sites, ScanStats.model_validate(stats)
