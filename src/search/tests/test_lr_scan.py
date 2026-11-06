"""/v1/lr (earthgrep_search.lr_scan) on the synthetic index and, for timing, the Rhode Island sample.

The real BoxAdapter (scanv2.find_sites, sample.read_sample) runs; the cell lookup reads the index files (or, for
the route, the box's cell cache is filled first) instead of the source COGs, so the tests stay offline.
"""

import threading

import numpy as np
import pytest
from fastapi.testclient import TestClient

from earthgrep import lr
from earthgrep.aef import DIM, decode
from earthgrep.search_v2 import LrRequest
from earthgrep_search import lr_scan, scanv2
from earthgrep_search.app import app
from earthgrep_search.index import Build, Scanner, load_build, resolve_build_dir

TOKEN = {"X-Internal-Token": "test-token"}


class IndexCells:
    """Every cell of the build's regions, for lookups by id (test only: an index-wide lookup does not scale)."""

    def __init__(self, build: Build, regions: list[int]) -> None:
        vec, ids = [], []
        for r in regions:
            raw = np.memmap(build.path / f"{build.regions[r]}.bin", dtype=np.uint8, mode="r")
            for off, n in zip(build.offsets[r].tolist(), build.counts[r].tolist(), strict=True):
                vec.append(np.asarray(raw[off : off + n * DIM]).view(np.int8).reshape(-1, DIM))
                ids.append(np.asarray(raw[off + n * DIM : off + n * (DIM + 8)]).view("<u8"))
        self.vec, self.ids = np.concatenate(vec), np.concatenate(ids)
        self.order = np.argsort(self.ids)
        self.lab = np.argmax(decode(self.vec) @ build.centroids.T, axis=1)

    def __call__(self, cell_ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        sorted_ids = self.ids[self.order]
        pos = np.searchsorted(sorted_ids, cell_ids).clip(0, len(sorted_ids) - 1)
        return self.vec[self.order][pos], sorted_ids[pos] == cell_ids


class Box(lr_scan.BoxAdapter):
    extra_seen: list[int] = []  # noqa: RUF012

    def find_sites(self, q, *, cells, score_offset, extra_clusters, req):
        self.extra_seen = extra_clusters.tolist()
        return super().find_sites(q, cells=cells, score_offset=score_offset, extra_clusters=extra_clusters, req=req)


def make_box(build: Build, scanner: Scanner) -> tuple[Box, IndexCells]:
    regions = build.region_index(["US"]) if "US-RI" not in build.regions else [0]
    cells = IndexCells(build, regions)
    return Box(build, scanner, scanv2.region_scope(build, regions), cells, top=20_000), cells


@pytest.fixture
def box(synthetic_index):
    b = load_build(resolve_build_dir(synthetic_index, "l40-2024"), "l40-2024")
    sc = Scanner(b, 1)
    yield make_box(b, sc)
    sc.close()


def request(cells: IndexCells, n_yes: int = 6, n_no: int = 0, **kw) -> dict:
    """Yes places: cells of the most common cluster (the 'thing'); no places: of the next one."""
    big = np.argsort(-np.bincount(cells.lab))
    yes = np.flatnonzero(cells.lab == big[0])[: 3 * n_yes].reshape(n_yes, 3)
    no = np.flatnonzero(cells.lab == big[1])[: 3 * n_no].reshape(n_no, 3)
    v = decode(cells.vec)
    anchor = v[np.r_[yes.ravel(), no.ravel()]].mean(axis=0)  # look-alikes pull the initial direction off
    places = [{"cell_ids": cells.ids[i].tolist(), "y": 1, "weight": 1.0} for i in yes]
    places += [{"cell_ids": cells.ids[i].tolist(), "y": -1, "weight": 1.0} for i in no]
    body = {"anchor": anchor.tolist(), "places": places, "regions": ["US"], "background": {"n": 1000}, "k_sites": 20}
    return body | kw | {"_yes_cluster": int(big[0])}


def lr_request(body: dict) -> LrRequest:
    return LrRequest.model_validate({k: v for k, v in body.items() if not k.startswith("_")})


def test_lr_fits_scans_and_returns_direction(box):
    b, cells = box
    body = request(cells, n_yes=12, n_no=12, return_cells=True)
    res = lr_scan.run_lr(lr_request(body), b)
    assert len(res.direction) == 65
    assert (res.fit.positives, res.fit.negatives) == (12, 12)
    assert body["_yes_cluster"] in b.extra_seen  # the yes cells' cluster is always read
    assert 0 < len(res.sites) <= 20
    assert res.sites[0].cells
    assert res.stats.scan_rule == "lr"
    assert res.stats.cells_scanned == b.scope_cells  # a small scope is scanned in full
    assert res.timings.total_ms >= res.timings.fit_ms
    w, bias = np.array(res.direction[:64]), res.direction[64]
    yes = decode(cells(np.array(body["places"][0]["cell_ids"], dtype=np.uint64))[0])
    assert (yes @ w + bias).mean() > 0  # the yes cells score as yes
    assert res.sites[0].similarity == pytest.approx(res.sites[0].cells[0].score)


def test_lr_thin_negatives_and_missing_cells(box):
    b, cells = box
    body = request(cells, n_yes=4)
    body["places"].append({"cell_ids": [123456789], "y": 1, "weight": 1.0})  # unknown cell: left out
    res = lr_scan.run_lr(lr_request(body), b)
    assert res.fit.positives == 4
    assert res.fit.model_extra
    assert res.fit.model_extra["thin_negatives"] is True


def test_index_sample_is_fixed_per_seed(box):
    b, _ = box
    ids1, vec1 = b.sample(500, seed=3)
    ids2, _ = b.sample(500, seed=3)
    ids3, _ = b.sample(500, seed=4)
    assert (ids1 == ids2).all()
    assert len(np.unique(ids1)) == 500
    assert not (ids1 == ids3).all()
    found_vec, found = IndexCells(b.build, b.scope.regions)(ids1)
    assert found.all()
    assert (found_vec == vec1).all()


def test_lr_too_few_yes(box):
    b, cells = box
    with pytest.raises(lr.LrError):
        lr_scan.run_lr(lr_request(request(cells, n_yes=2)), b)


def test_lr_busy(box, monkeypatch):
    b, cells = box
    monkeypatch.setattr(lr_scan, "_SLOTS", threading.BoundedSemaphore(1))
    monkeypatch.setattr(lr_scan, "LR_QUEUE_WAIT_S", 0.01)
    lr_scan._SLOTS.acquire()
    with pytest.raises(lr_scan.LrBusy):
        lr_scan.run_lr(lr_request(request(cells)), b)


def test_lr_route(monkeypatch, synthetic_index, tmp_path, loaded):
    b = load_build(resolve_build_dir(synthetic_index, "l40-2024"), "l40-2024")
    cells = IndexCells(b, b.region_index(["US"]))
    body = lr_request(request(cells, n_yes=5, n_no=5)).model_dump(mode="json")
    for k, v in {"INDEX_DIR": synthetic_index, "CACHE_DIR": tmp_path / "cache", "WORKERS": "1"}.items():
        monkeypatch.setenv(f"EARTHGREP_{k}", str(v))
    monkeypatch.setenv("SEARCH_INTERNAL_TOKEN", "test-token")
    with TestClient(app) as c:
        loaded(c)
        ids = np.array([i for p in body["places"] for i in p["cell_ids"]], np.uint64)
        c.app.state.search.cells.put("l40-2024", ids, cells(ids)[0])  # as earlier searches would have
        r = c.post("/v1/lr", json=body, headers=TOKEN)
        assert r.status_code == 200, r.text
        assert len(r.json()["direction"]) == 65
        assert r.json()["fit"]["positives"] == 5
        too_few = body | {"places": body["places"][:2]}
        assert c.post("/v1/lr", json=too_few, headers=TOKEN).status_code == 422
        assert c.post("/v1/lr", json=body | {"scope_id": "sc1"}, headers=TOKEN).status_code == 501
        assert c.post("/v1/lr", json=body, headers={}).status_code == 401


def test_lr_timing_on_ri_sample(ri_build):
    """Rhode Island (1.8 M cells, scanned in full: below n): the whole call on a laptop, 2 scan processes."""
    b = load_build(ri_build, "l40-2024")
    sc = Scanner(b, 2)
    try:
        box, cells = make_box(b, sc)
        body = request(cells, n_yes=20, n_no=20, k_sites=100, background={"n": 20_000}, regularization={"cv": True})
        res = lr_scan.run_lr(lr_request(body), box)
    finally:
        sc.close()
    t = res.timings
    print(f"RI LR: read {t.read_ms:.0f} ms, fit {t.fit_ms:.0f} ms, scan {t.scan_ms:.0f} ms, total {t.total_ms:.0f} ms")
    assert res.stats.cells_scanned == b.cells
    assert len(res.sites) == 100
    assert t.fit_ms < 3000
    assert t.total_ms < 20_000


def test_background_read_once_per_search(box, monkeypatch):
    b, _ = box
    calls = []
    real = lr_scan.sample.read_sample
    monkeypatch.setattr(lr_scan.sample, "read_sample", lambda *a: calls.append(a) or real(*a))
    monkeypatch.setattr(lr_scan, "_BACKGROUND", lr_scan.OrderedDict())
    first = b.sample(300, seed=9)
    again = b.sample(300, seed=9)
    other = b.sample(300, seed=10)
    assert len(calls) == 2  # seed 9 read once
    assert again[0] is first[0]
    assert not (other[0] == first[0]).all()


def test_gather_matches_a_plain_read():
    rng = np.random.default_rng(0)
    mm = rng.integers(0, 255, 100_000, dtype=np.uint8)
    starts = np.sort(rng.integers(0, len(mm) - 64, 1000))
    assert (lr_scan.sample.gather(mm, starts, 64) == mm[starts[:, None] + np.arange(64)]).all()


def test_scan_budget_is_time_aware():
    rule = 200_000_000
    assert lr_scan.scan_budget(rule, 10**10, 6_000_000, 30.0, 10e6) == rule  # time enough
    assert lr_scan.scan_budget(rule, 10**10, 6_000_000, 10.0, 10e6) == 100_000_000  # the time left decides
    assert lr_scan.scan_budget(rule, 10**10, 6_000_000, -5.0, 10e6) == 6_000_000  # never below n
    assert lr_scan.scan_budget(1_000, 1_000, 6_000_000, -5.0, 10e6) == 1_000  # ... or the scope


def test_late_call_scans_less_and_reports_it(box, monkeypatch):
    b, cells = box
    monkeypatch.setattr(lr_scan.RATE, "value", 1.0)  # a very slow box: 1 cell/s, so the time left allows ~37
    res = lr_scan.run_lr(lr_request(request(cells)), b, scan_n=100)  # LR rule: 4 % = 180 cells; floor n = 100
    assert res.stats.cells_scanned < b.scope_cells
    assert res.stats.model_extra["time_capped"] is True
    assert res.timings.model_extra["wait_ms"] >= 0


def test_deadline_spent_while_waiting_is_busy(box):
    b, cells = box
    with pytest.raises(lr_scan.LrBusy):
        lr_scan.run_lr(lr_request(request(cells)), b, t_start=lr_scan.time.perf_counter() - 35)


def test_cancel_and_errors_free_the_slot(box):
    b, cells = box
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(lr_scan.LrCancelled):
        lr_scan.run_lr(lr_request(request(cells)), b, cancel=cancel)
    with pytest.raises(lr.LrError):
        lr_scan.run_lr(lr_request(request(cells, n_yes=2)), b)
    slots = [lr_scan._SLOTS.acquire(blocking=False) for _ in range(lr_scan.LR_MAX_CONCURRENT_SCANS)]
    assert all(slots)  # both slots free again
    for _ in slots:
        lr_scan._SLOTS.release()


def test_scan_rate_learns():
    r = lr_scan.ScanRate(default=10e6, alpha=0.5)
    r.update(100_000_000, 20.0)  # 5 M cells/s
    assert r.value == pytest.approx(7.5e6)
    r.update(10, 1.0)  # too small to count
    assert r.value == pytest.approx(7.5e6)


def test_lr_fit_only_returns_the_direction_without_scanning(box):
    b, cells = box
    body = request(cells, n_yes=12, n_no=12, scan=False)
    res = lr_scan.run_lr(lr_request(body), b)
    assert res.sites == []
    assert res.stats.cells_scanned == 0
    w, bias = np.array(res.direction[:64]), res.direction[64]
    yes = decode(cells(np.array(body["places"][0]["cell_ids"], dtype=np.uint64))[0])
    assert (yes @ w + bias).mean() > 0
