from pathlib import Path

import numpy as np
import pytest

from bench40m import exact, simulate
from bench40m.pca import load_basis
from bench40m.topk import expected_recall
from earthgrep.aef import MASKED
from earthgrep.testing import make_layer, unit
from earthgrep_index.layerview import LayerView, dequantise_rows, internal_ids

MOMENTS = Path(__file__).resolve().parents[1] / "results" / "pca_moments_l40_2024.npz"
VARIANTS = [v for v in simulate.VARIANTS if v["name"] in ("pca16-b4", "pca24-float", "raw64-b5", "sign64")]


def _setup(tmp_path, n_q=3):
    make_layer(tmp_path / "l40", level_m=40, size=48, masked_frac=0.2, seed=7)
    layer = LayerView(tmp_path / "l40")
    q = unit(np.random.default_rng(3).normal(size=(n_q, 64))).astype(np.float32)
    ex = exact.exact_scan(layer, q, top_n=200, bins=exact.BINS, workers=2, shard_dir=tmp_path / "ex", chunk=500)
    basis, _ = load_basis(MOMENTS)
    ranges = simulate.fit_variant_ranges(layer, basis, n=2000, seed=0)
    return layer, q, ex, basis, ranges


def _all_valid(layer):
    ids, f = [], []
    for t in range(len(layer.tiles)):
        v = np.asarray(layer.vectors(t))
        ok = np.flatnonzero(v[:, 0] != MASKED)
        ids.append(internal_ids(t, ok))
        f.append(dequantise_rows(v[ok]))
    return np.concatenate(ids), np.concatenate(f)


def test_simulated_recall_lies_within_explicit_tie_bounds(tmp_path):
    layer, q, ex, basis, ranges = _setup(tmp_path)
    sim = simulate.simulate(
        layer, q, ex["ids"], VARIANTS, basis, ranges, c_max=400, workers=2, shard_dir=tmp_path / "sim", chunk=700
    )
    ids, f = _all_valid(layer)
    for v_i, var in enumerate(VARIANTS):
        s = simulate.approx_scores(f, var, basis, ranges, q)
        for j in range(len(q)):
            exact_top = set(ex["ids"][j][:50].tolist())
            for c in (50, 100, 250):
                t = np.sort(s[:, j])[::-1][c - 1]
                above = ids[s[:, j] > t]
                tied = ids[s[:, j] == t]
                slots = c - len(above)
                hit_gt = len(exact_top & set(above.tolist()))
                hit_tied = len(exact_top & set(tied.tolist()))
                best = (hit_gt + min(hit_tied, slots)) / 50
                worst = (hit_gt + max(0, slots - (len(tied) - hit_tied))) / 50
                got = expected_recall(
                    sim["approx_at_exact"][v_i, j],
                    sim["approx_top"][v_i, j],
                    50,
                    c,
                    sim["n_valid"],
                    int(sim["extra_eq"][v_i, j]),
                )
                assert worst - 1e-9 <= got <= best + 1e-9, (var["name"], j, c, worst, got, best)


def test_approx_at_exact_equals_scores_of_the_exact_cells(tmp_path):
    layer, q, ex, basis, ranges = _setup(tmp_path, n_q=2)
    sim = simulate.simulate(
        layer, q, ex["ids"], VARIANTS, basis, ranges, c_max=100, workers=1, shard_dir=tmp_path / "sim", chunk=1000
    )
    for v_i, var in enumerate(VARIANTS):
        direct = simulate.approx_scores(dequantise_rows(layer.gather(ex["ids"][0])), var, basis, ranges, q)[:, 0]
        np.testing.assert_allclose(sim["approx_at_exact"][v_i, 0], direct, atol=2e-6)


def test_simulation_resumes_from_shards(tmp_path, monkeypatch):
    layer, q, ex, basis, ranges = _setup(tmp_path, n_q=2)
    a = simulate.simulate(
        layer, q, ex["ids"], VARIANTS, basis, ranges, c_max=50, workers=2, shard_dir=tmp_path / "sim", chunk=1000
    )
    monkeypatch.setattr(simulate, "_simulate_shard", lambda *a, **k: pytest.fail("shard recomputed"))
    b = simulate.simulate(
        layer, q, ex["ids"], VARIANTS, basis, ranges, c_max=50, workers=2, shard_dir=tmp_path / "sim", chunk=1000
    )
    np.testing.assert_array_equal(a["approx_top"], b["approx_top"])
    np.testing.assert_array_equal(a["extra_eq"], b["extra_eq"])


def test_extra_eq_counts_ties_beyond_c_max(tmp_path):
    layer, q, ex, basis, ranges = _setup(tmp_path, n_q=2)
    # Query entries on a 1/64 grid make every sign score (a sum of +-q_i) exact in float32, so it does not depend on
    # the summation order. OpenBLAS (VM) orders the sum differently for a 500-row chunk than for the full matrix,
    # and the test compares the chunked stream with one full matmul bit for bit.
    q = np.round(q * 64) / np.float32(64)
    sign = [v for v in simulate.VARIANTS if v["name"] == "sign64"]
    sim = simulate.simulate(
        layer, q, ex["ids"], sign, basis, ranges, c_max=60, workers=2, shard_dir=tmp_path / "sim", chunk=500
    )
    _, f = _all_valid(layer)
    for j in range(2):
        s = np.sort(simulate.approx_scores(f, sign[0], basis, ranges, q)[:, j])[::-1]
        np.testing.assert_array_equal(sim["approx_top"][0, j], s[:60])
        assert sim["extra_eq"][0, j] == int((s[60:] == s[59]).sum())


def test_variants_are_the_planned_25():
    names = [v["name"] for v in simulate.VARIANTS]
    assert len(names) == 25
    assert {"pca16-b4", "pca48-b8", "pca32-float", "raw64-b6", "sign64"} <= set(names)


def test_recall_table_shape():
    approx_top = np.sort(np.random.default_rng(0).random((1, 1, 1000)), axis=2)[:, :, ::-1].astype(np.float32)
    at_exact = approx_top[:, :, :200].copy()
    extra = np.zeros((1, 1), np.int64)
    table = simulate.recall_table(approx_top, extra, at_exact, ["v"], ["q"], n_valid=10**6, ks=(10, 100), ys=(1, 2))
    assert table["v"]["q"]["10"]["1"] == 1.0
    assert set(table["v"]["q"]["100"]) == {"1", "2"}


def test_shards_of_an_older_format_are_refused(tmp_path, monkeypatch):
    layer, q, ex, basis, ranges = _setup(tmp_path, n_q=2)
    monkeypatch.setattr(simulate, "SHARD_FORMAT", simulate.SHARD_FORMAT - 1)
    simulate.simulate(
        layer, q, ex["ids"], VARIANTS, basis, ranges, c_max=50, workers=1, shard_dir=tmp_path / "s", chunk=1000
    )
    monkeypatch.setattr(simulate, "SHARD_FORMAT", simulate.SHARD_FORMAT + 1)
    with pytest.raises(ValueError, match="different"):
        simulate.simulate(
            layer, q, ex["ids"], VARIANTS, basis, ranges, c_max=50, workers=1, shard_dir=tmp_path / "s", chunk=1000
        )


def test_sim_shards_are_kept_per_exact_run_and_basis(tmp_path):
    a = simulate.sim_work_dir(tmp_path, "RUN", "0123456789abcdef")
    assert a == tmp_path / "work" / "sim-RUN-01234567"
    assert a != simulate.sim_work_dir(tmp_path, "RUN", "fedcba9876543210")


def test_processes_give_the_same_simulation_as_threads(tmp_path):
    layer, q, ex, basis, ranges = _setup(tmp_path, n_q=2)
    kw = dict(c_max=50, workers=2, chunk=1000)
    a = simulate.simulate(layer, q, ex["ids"], VARIANTS, basis, ranges, shard_dir=tmp_path / "t", **kw)
    b = simulate.simulate(layer, q, ex["ids"], VARIANTS, basis, ranges, shard_dir=tmp_path / "p", processes=True, **kw)
    for key in ("approx_top", "extra_eq", "approx_at_exact"):
        np.testing.assert_array_equal(a[key], b[key])
    assert a["n_valid"] == b["n_valid"]


def test_projection_with_processes_counts_the_timed_cells(tmp_path):
    layer, q, ex, basis, ranges = _setup(tmp_path, n_q=2)
    t = simulate.project(layer, q, ex["ids"], VARIANTS[:2], basis, ranges, workers=2, tiles_per_worker=1)
    p = simulate.project(
        layer, q, ex["ids"], VARIANTS[:2], basis, ranges, workers=2, tiles_per_worker=1, processes=True
    )
    assert p["cells_timed"] == t["cells_timed"] == layer.n_valid
