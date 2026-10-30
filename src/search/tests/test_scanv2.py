import numpy as np
import pytest

from earthgrep.aef import decode
from earthgrep.search_v2 import ScanRule
from earthgrep_search import scanv2
from earthgrep_search.index import Scanner, load_build, resolve_build_dir


def all_cells(build):
    """Every (vector, id, region index) of a build in file order (= row order per region)."""
    vecs, ids, regs = [], [], []
    for r, name in enumerate(build.regions):
        raw = np.fromfile(build.path / f"{name}.bin", dtype=np.uint8)
        for c in np.flatnonzero(build.counts[r]):
            off, n = build.offsets[r, c], build.counts[r, c]
            vecs.append(raw[off : off + n * 64].view(np.int8).reshape(n, 64))
            ids.append(raw[off + n * 64 : off + n * 72].view("<u8"))
            regs.append(np.full(n, r))
    return np.concatenate(vecs), np.concatenate(ids), np.concatenate(regs)


@pytest.fixture
def build(synthetic_index):
    return load_build(resolve_build_dir(synthetic_index, "l40-2024"), "l40-2024")


@pytest.mark.parametrize("processes", [1, 2])
def test_exact_scope_scan_matches_brute_force(build, processes):
    scope = scanv2.region_scope(build, [0, 1])
    vec, ids, regs = all_cells(build)
    Q = decode(vec[[5, 900]])
    vec, ids = vec[regs < 2], ids[regs < 2]
    S = decode(vec) @ Q.T
    sc = Scanner(build, processes, chunk_rows=700)
    try:
        p = scanv2.plan_scope(build, Q[0], scope, scope.cells)
        assert p.exact
        assert p.cells == scope.cells == len(ids)
        results, _ = scanv2.run_scope(sc, p, scope, Q, top=50)
    finally:
        sc.close()
    for qi, (s, got, reg, voff) in enumerate(results):
        order = np.lexsort((ids, -S[:, qi]))[:50]
        assert np.array_equal(got, ids[order])
        np.testing.assert_allclose(s, S[order, qi], atol=1e-6)
        assert np.array_equal(scanv2.read_vectors(build, reg, voff), vec[order])  # vector offsets point at them


def test_plan_scope_budget_and_extra_clusters(build, tmp_path):
    scope = scanv2.region_scope(build, [0, 1])
    q = build.centroids[3]
    p = scanv2.plan_scope(build, q, scope, 450)
    per = scope.counts.sum(0)
    assert p.clusters[0] == 3
    assert p.cells >= 450 > per[p.clusters[:-1]].sum()
    p2 = scanv2.plan_scope(build, q, scope, 450, extra_clusters=[9, 3, 9])
    assert 9 in p2.clusters.tolist()
    assert len(set(p2.clusters.tolist())) == len(p2.clusters)


def test_budget_rule():
    assert scanv2.budget(ScanRule.base, 1_800_000, 6_000_000, 0.004, 655_360) == 1_800_000  # small: in full
    assert scanv2.budget(ScanRule.base, 13_000_000, 6_000_000, 0.004, 0) == 6_000_000
    assert scanv2.budget(ScanRule.base, 4_900_000_000, 6_000_000, 0.004, 0) == 29_400_000
    assert scanv2.budget(ScanRule.lr, 430_000_000, 6_000_000, 0.004, 0) == 17_200_000
    assert scanv2.budget(ScanRule.lr, 27_000_000_000, 6_000_000, 0.004, 0) == 400_000_000
    assert scanv2.budget(None, 1_000_000, 6_000_000, 0.01, 1000) == 10_000  # MS2 rule when none is named


class Sink:
    def put(self, layer, ids, vecs):
        self.ids, self.vecs = ids, vecs


def test_find_sites_best_cells_and_cache(build):
    sc = Scanner(build, 1)
    cache = Sink()
    q = decode(all_cells(build)[0][[42]])[0]
    scope = scanv2.region_scope(build, [0, 1])
    try:
        res = scanv2.find_sites(
            build, sc, scope, q, cells=4500, k_sites=20, top=500, return_cells=True, cell_vectors=True, cache=cache
        )
        lr = scanv2.find_sites(build, sc, scope, 2 * q, cells=100, k_sites=5, top=500, score_offset=-1.0)
    finally:
        sc.close()
    assert 1 <= len(res.sites) <= 20
    for s in res.sites:
        assert 1 <= len(s["cells"]) <= 10
        scores = [c["score"] for c in s["cells"]]
        assert scores == sorted(scores, reverse=True)
        assert scores[0] == s["similarity"]
        assert all(len(c["vector"]) == 64 for c in s["cells"])
    ids = np.array([c["cell_id"] for s in res.sites for c in s["cells"]], np.uint64)
    assert np.array_equal(cache.ids, ids)
    vecs = cache.vecs
    np.testing.assert_allclose(decode(vecs[:1])[0], res.sites[0]["cells"][0]["vector"], atol=1e-6)
    assert lr.sites[0]["similarity"] == pytest.approx(2 * res.sites[0]["similarity"] - 1, abs=1e-5)
    assert "cells" not in lr.sites[0]
    assert lr.stats["cells_in_scope"] == 4500
