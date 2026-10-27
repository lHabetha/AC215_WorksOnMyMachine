import numpy as np
import pytest

from earthgrep.aef import DIM, decode
from earthgrep_search.index import Scanner, load_build, merge_top, pieces, plan, resolve_build_dir, split


def all_cells(build):
    """Every (vector, id, region index) of a build, read the plain way."""
    vecs, ids, regs = [], [], []
    for r, name in enumerate(build.regions):
        raw = np.fromfile(build.path / f"{name}.bin", dtype=np.uint8)
        for c in np.flatnonzero(build.counts[r]):
            off, n = build.offsets[r, c], build.counts[r, c]
            vecs.append(raw[off : off + n * DIM].view(np.int8).reshape(n, DIM))
            ids.append(raw[off + n * DIM : off + n * (DIM + 8)].view("<u8"))
            regs.append(np.full(n, r))
    return np.concatenate(vecs), np.concatenate(ids), np.concatenate(regs)


@pytest.fixture
def build(synthetic_index):
    return load_build(resolve_build_dir(synthetic_index, "l40-2024"), "l40-2024")


def test_load_build(build):
    assert build.k == 16
    assert build.regions == ("US-AA", "US-BB", "US-NONE")
    assert build.served == ("US-AA", "US-BB")
    assert build.cells == 5000
    assert build.region_index(["US"]) == [0, 1]
    assert build.region_index(["US-BB", "US-BB"]) == [1]
    assert build.region_index(["ALL"]) == [0, 1]
    with pytest.raises(KeyError):
        build.region_index(["DE"])  # a country with no regions in the build
    with pytest.raises(KeyError):
        build.region_index(["US-NONE"])


def test_load_build_rejects_truncated_shard(synthetic_index):
    path = resolve_build_dir(synthetic_index, "l40-2024")
    with open(path / "US-BB.bin", "r+b") as f:
        f.truncate(1000)
    with pytest.raises(ValueError, match="do not tile"):
        load_build(path, "l40-2024")


def test_resolve_build_prefers_current_then_newest(tmp_path, index_writer):
    write_index = index_writer
    write_index(tmp_path)
    (tmp_path / "l40-2024" / "test-k16-build").rename(tmp_path / "l40-2024" / "b-2")
    write_index(tmp_path)
    (tmp_path / "l40-2024" / "test-k16-build").rename(tmp_path / "l40-2024" / "b-1")
    assert resolve_build_dir(tmp_path, "l40-2024").name == "b-2"
    (tmp_path / "l40-2024" / "current").symlink_to("b-1")
    assert resolve_build_dir(tmp_path, "l40-2024").name == "b-1"
    assert resolve_build_dir(tmp_path, "l40-2024", "b-2").name == "b-2"
    with pytest.raises(FileNotFoundError):
        resolve_build_dir(tmp_path / "missing", "l40-2024")


def test_plan_follows_the_scan_rule(build):
    q = build.centroids[3]
    regions = [0, 1]
    p = plan(build, q, regions, scan_fraction=0.1, min_cells=0)
    per = build.counts[regions].sum(0)
    assert p.clusters[0] == 3  # nearest centroid first
    assert p.budget == 450
    assert p.total == 4500
    assert p.cells == per[p.clusters].sum() >= 450
    assert per[p.clusters[:-1]].sum() < 450  # stops at the first prefix reaching the budget
    p2 = plan(build, q, regions, scan_fraction=0.1, min_cells=2000)  # the floor wins
    assert p2.budget == 2000
    assert p2.cells >= 2000
    assert plan(build, q, regions, 1.0, 0).exact
    assert plan(build, q, regions, 0.004, 10**9).exact


def test_split_and_pieces_cover_the_plan(build):
    p = plan(build, build.centroids[0], [0, 1], 1.0, 0)
    work = pieces(build, p, max_rows=50)
    assert (work[:, 4] - work[:, 3]).max() <= 50
    assert (work[:, 4] - work[:, 3]).sum() == 4500
    parts = split(work, 3)
    assert sum(len(x) for x in parts) == len(work)
    assert len(parts) == 3


@pytest.mark.parametrize("processes", [1, 2])
def test_exact_scan_matches_brute_force(build, processes):
    vec, ids, regs = all_cells(build)
    served = np.isin(regs, [0, 1])
    rng = np.random.default_rng(1)
    Q = decode(vec[rng.choice(np.flatnonzero(served), 3)])
    sc = Scanner(build, processes, chunk_rows=700)
    try:
        p = plan(build, Q[0], [0, 1], 1.0, 0)
        results, stats = sc.run(p, Q, top=40)
    finally:
        sc.close()
    S = decode(vec[served]) @ Q.T
    for qi, (s, got_ids, got_reg) in enumerate(results):
        order = np.lexsort((ids[served], -S[:, qi]))[:40]
        assert np.array_equal(got_ids, ids[served][order])
        np.testing.assert_allclose(s, S[order, qi], rtol=0, atol=1e-6)
        assert np.array_equal(got_reg, regs[served][order])
    assert stats["processes"] >= 1


def test_cluster_scan_scores_only_planned_clusters(build):
    sc = Scanner(build, 1)
    q = build.centroids[5]
    p = plan(build, q, [0], 0.0001, 0)
    assert len(p.clusters) == 1
    ((_s, ids, regs),), _ = sc.run(p, q[None], top=10_000)
    assert len(ids) == build.counts[0, p.clusters[0]]
    assert set(regs.tolist()) == {0}


def test_merge_top_breaks_ties_by_id():
    a = (np.array([0.9, 0.5], np.float32), np.array([7, 1], np.uint64), np.array([0, 0], np.int16))
    b = (np.array([0.9, 0.1], np.float32), np.array([3, 2], np.uint64), np.array([1, 1], np.int16))
    _s, ids, reg = merge_top([a, b], 3)
    assert ids.tolist() == [3, 7, 1]
    assert reg.tolist() == [1, 0, 0]


def test_scan_processes_use_one_blas_thread(build):
    import os

    sc = Scanner(build, 2)
    assert sc.pool is not None
    try:
        envs = [sc.pool.submit(os.getenv, "OPENBLAS_NUM_THREADS").result() for _ in range(2)]
    finally:
        sc.close()
    assert envs == ["1", "1"]
