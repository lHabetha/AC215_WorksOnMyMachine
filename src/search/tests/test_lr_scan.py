"""/v1/lr core (earthgrep_search.lr_scan) on the synthetic index and, for timing, the Rhode Island sample.

IndexBox is a test stand-in for the box adapter over agent 3's v2 scan path: cells looked up in the index files,
background sampled from them, scans through index.plan + Scanner.run + make_sites (the MS2 path).
"""

import threading

import numpy as np
import pytest

from earthgrep import lr
from earthgrep.aef import DIM, decode
from earthgrep.search_v2 import LrRequest, ScanStats
from earthgrep_search import lr_scan
from earthgrep_search.index import Build, Plan, Scanner, load_build, plan, resolve_build_dir
from earthgrep_search.sites import make_sites


class IndexBox:
    def __init__(self, build: Build, scanner: Scanner, regions: list[int]) -> None:
        self.build, self.scanner, self.regions = build, scanner, regions
        self.centroids = build.centroids
        self.scope_cells = int(build.counts[regions].sum())
        self.extra_seen: np.ndarray | None = None
        self.yes_cluster = -1
        self.vec, self.ids = [], []
        for r in regions:
            raw = np.memmap(build.path / f"{build.regions[r]}.bin", dtype=np.uint8, mode="r")
            for off, n in zip(build.offsets[r].tolist(), build.counts[r].tolist(), strict=True):
                self.vec.append(np.asarray(raw[off : off + n * DIM]).view(np.int8).reshape(-1, DIM))
                self.ids.append(np.asarray(raw[off + n * DIM : off + n * (DIM + 8)]).view("<u8"))
        self.vec, self.ids = np.concatenate(self.vec), np.concatenate(self.ids)
        self.order = np.argsort(self.ids)

    def lookup_cells(self, cell_ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        pos = np.searchsorted(self.ids[self.order], cell_ids).clip(0, len(self.ids) - 1)
        found = self.ids[self.order][pos] == cell_ids
        return self.vec[self.order][pos], found

    def sample(self, n: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
        i = np.random.default_rng(seed).choice(len(self.ids), min(n, len(self.ids)), replace=False)
        return self.ids[i], self.vec[i]

    def find_sites(self, q, *, cells, score_offset, extra_clusters, req):
        self.extra_seen = extra_clusters
        norm = float(np.linalg.norm(q))
        p = plan(self.build, q / norm, self.regions, 1e-9, cells)
        per = self.build.counts[self.regions].sum(axis=0)
        cl = np.concatenate([p.clusters, np.setdiff1d(extra_clusters, p.clusters)])
        cl = cl[per[cl] > 0]
        p = Plan(self.regions, cl, int(per[cl].sum()), p.budget, p.total)
        ((s, ids, reg),), _ = self.scanner.run(p, (q / norm)[None, :], 20_000)
        names = [self.build.regions[r] for r in reg.tolist()]
        z = s.astype(np.float64) * norm + score_offset
        sites = make_sites(z, ids, names, k_sites=req.k_sites, merge_m=req.merge_m, exclude=req.exclude)
        stats = ScanStats(
            layer="l40-2024",
            mode="exact" if p.exact else "clusters",
            scan_rule="lr",
            regions=[self.build.regions[r] for r in self.regions],
            cells_in_scope=p.total,
            cells_scanned=p.cells,
            clusters_probed=len(cl),
            ms=0.0,
            build_id=self.build.build_id,
        )
        return sites, stats


@pytest.fixture
def box(synthetic_index):
    b = load_build(resolve_build_dir(synthetic_index, "l40-2024"), "l40-2024")
    sc = Scanner(b, 1)
    yield IndexBox(b, sc, b.region_index(["US"]))
    sc.close()


def request(box: IndexBox, n_yes: int = 6, n_no: int = 0, **kw) -> LrRequest:
    """Yes places: cells of one cluster (the 'thing'); no places: cells of another; anchor = mean of the yes cells."""
    v = decode(box.vec)
    lab = np.argmax(v @ box.centroids.T, axis=1)
    big = np.argsort(-np.bincount(lab))  # the two most common clusters: the thing and a look-alike
    box.yes_cluster = int(big[0])
    yes = np.flatnonzero(lab == big[0])[: 3 * n_yes].reshape(n_yes, 3)
    no = np.flatnonzero(lab == big[1])[: 3 * n_no].reshape(n_no, 3)
    anchor = v[yes.ravel()].mean(axis=0) + v[no.ravel()].mean(axis=0) if n_no else v[yes.ravel()].mean(axis=0)
    places = [{"cell_ids": box.ids[i].tolist(), "y": 1, "weight": 1.0} for i in yes]
    places += [{"cell_ids": box.ids[i].tolist(), "y": -1, "weight": 1.0} for i in no]
    body = {"anchor": anchor.tolist(), "places": places, "regions": ["US"], "background": {"n": 1000}, "k_sites": 20}
    return LrRequest.model_validate(body | kw)


def test_lr_fits_scans_and_returns_direction(box):
    res = lr_scan.run_lr(request(box, n_yes=12, n_no=12), box)
    assert len(res.direction) == 65
    assert res.fit.positives == 12 and res.fit.negatives == 12  # noqa: PT018
    assert box.yes_cluster in box.extra_seen.tolist()  # the yes cells' cluster is always read
    assert 0 < len(res.sites) <= 20
    assert res.stats.cells_scanned == box.scope_cells  # a small scope is scanned in full
    assert res.timings.total_ms >= res.timings.fit_ms
    w, b = np.array(res.direction[:64]), res.direction[64]
    yes_vec = decode(box.lookup_cells(np.array(request(box).places[0].cell_ids, dtype=np.uint64))[0])
    assert (yes_vec @ w + b).mean() > 0  # the yes cells score as yes


def test_lr_thin_negatives_and_missing_cells(box):
    req = request(box, n_yes=4)
    req.places.append(req.places[0].model_copy(update={"cell_ids": [123456789]}))  # unknown cell: left out
    res = lr_scan.run_lr(req, box)
    assert res.fit.positives == 4
    assert res.fit.model_extra
    assert res.fit.model_extra["thin_negatives"] is True


def test_lr_too_few_yes(box):
    with pytest.raises(lr.LrError):
        lr_scan.run_lr(request(box, n_yes=2), box)


def test_lr_busy(box, monkeypatch):
    monkeypatch.setattr(lr_scan, "_SLOTS", threading.BoundedSemaphore(1))
    monkeypatch.setattr(lr_scan, "LR_QUEUE_WAIT_S", 0.01)
    lr_scan._SLOTS.acquire()
    with pytest.raises(lr_scan.LrBusy):
        lr_scan.run_lr(request(box), box)


def test_lr_timing_on_ri_sample(ri_build):
    """Rhode Island (1.8 M cells, scanned in full: below n): the whole call on a laptop, 2 scan processes."""
    b = load_build(ri_build, "l40-2024")
    sc = Scanner(b, 2)
    try:
        box = IndexBox(b, sc, [0])
        res = lr_scan.run_lr(
            request(box, n_yes=20, n_no=20, k_sites=100, background={"n": 20_000}, regularization={"cv": True}), box
        )
    finally:
        sc.close()
    t = res.timings
    print(f"RI LR: read {t.read_ms:.0f} ms, fit {t.fit_ms:.0f} ms, scan {t.scan_ms:.0f} ms, total {t.total_ms:.0f} ms")
    assert res.stats.cells_scanned == b.cells
    assert len(res.sites) == 100
    assert t.fit_ms < 3000
    assert t.total_ms < 20_000
