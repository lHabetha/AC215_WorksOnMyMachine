from pathlib import Path

import numpy as np
import pytest

from bench40m.pca import basis_for, basis_hash, energy_kept, load_basis, us_average

MOMENTS = Path(__file__).resolve().parents[1] / "results" / "pca_moments_l40_2024.npz"


def test_basis_orthonormal_and_sorted():
    basis, eig = load_basis(MOMENTS)
    np.testing.assert_allclose(basis.T @ basis, np.eye(64), atol=1e-10)
    assert np.all(np.diff(eig) <= 0)
    big = np.abs(basis).argmax(0)
    assert np.all(basis[big, np.arange(64)] > 0)  # sign convention: largest entry of each column is positive


def test_us_average_matches_spectrum():
    # experiments/first-tests/out/pca_f4/spectrum.json, uncentered cumulative fraction at k = 8, 16, 24, 32, 48
    _, eig = load_basis(MOMENTS)
    assert us_average(eig, [8, 16, 24, 32, 48]) == pytest.approx([0.6597, 0.8188, 0.9061, 0.9522, 0.9901], abs=1e-4)


def test_energy_kept_full_basis_is_one_and_monotone():
    basis, _ = load_basis(MOMENTS)
    x = np.random.default_rng(0).normal(size=(5, 64))
    e = energy_kept(x, basis, [8, 32, 64])
    np.testing.assert_allclose(e[:, -1], 1.0)
    assert np.all(np.diff(e, axis=1) >= 0)


def test_basis_hash_stable():
    basis, _ = load_basis(MOMENTS)
    assert basis_hash(basis) == basis_hash(load_basis(MOMENTS)[0])
    assert len(basis_hash(basis)) == 16
    assert basis_hash(basis) != basis_hash(-basis)


def test_basis_for_uses_the_stored_file_and_checks_it_against_the_moments(tmp_path):
    basis, eig = load_basis(MOMENTS)
    path = tmp_path / "basis.npz"
    b1, _, h1 = basis_for(MOMENTS, path)  # first call writes the file
    assert path.exists()
    assert h1 == basis_hash(b1)
    np.savez(path, basis=basis + 1e-13, eigenvalues=eig, basis_hash=basis_hash(basis + 1e-13))  # another BLAS
    b2, _, h2 = basis_for(MOMENTS, path)
    assert h2 == basis_hash(basis + 1e-13)  # the stored basis wins; its hash identifies it
    np.testing.assert_array_equal(b2, basis + 1e-13)
    np.savez(path, basis=basis + 1e-6, eigenvalues=eig, basis_hash="x")
    with pytest.raises(ValueError, match="does not match"):
        basis_for(MOMENTS, path)


def test_check_exact_run_rejects_other_layer_or_queries(tmp_path):
    from bench40m.pca import check_exact_run
    from earthgrep.testing import make_layer
    from earthgrep_index.layerview import LayerView

    make_layer(tmp_path, level_m=40, size=8)
    layer = LayerView(tmp_path)
    q = np.eye(2, 64, dtype=np.float32)
    ex = {"tile_ids": np.array(layer.tile_ids), "q": q, "query_ids": np.array(["a", "b"])}
    check_exact_run(ex, layer, ["a", "b"], q)
    with pytest.raises(ValueError, match="tiles"):
        check_exact_run(ex | {"tile_ids": np.array(["other", "x"])}, layer, ["a", "b"], q)
    with pytest.raises(ValueError, match="queries"):
        check_exact_run(ex, layer, ["a", "b"], q[::-1].copy())


def test_stats_reports_mean_median_min():
    from bench40m.pca import _stats

    e = np.array([[0.2, 0.5], [0.4, 0.9], [0.9, 1.0]])
    assert _stats(e, [8, 16])["8"] == {"mean": 0.5, "median": 0.4, "min": 0.2}


def test_concept_rows_split_by_visual_check():
    from bench40m.pca import concept_row

    e = np.array([[0.2, 0.5], [0.4, 0.9], [0.9, 1.0]])
    checks = {"a": {"status": "ok"}, "b": {"status": "off_target"}, "c": {"status": "ok"}}
    row = concept_row("x", "rare", ["a", "b", "c"], e, e[:1], [8, 16], checks)
    assert row["seed_cells"]["8"]["mean"] == 0.5
    assert row["seed_cells_visual_ok"]["n"] == 2
    assert row["seed_cells_visual_ok"]["8"]["mean"] == 0.55
    assert concept_row("x", "rare", ["a"], e[:1], e[:1], [8, 16], None).get("seed_cells_visual_ok") is None


def test_load_visual_check_must_belong_to_the_seeds_file(tmp_path):
    import json

    from bench40m.pca import load_visual_check

    seeds_path = tmp_path / "seeds-v9.json"
    seeds = {"seeds": [{"seed_id": "a"}, {"seed_id": "b"}]}
    good = {"seeds_file": "seeds-v9.json", "checks": {"a": {"status": "ok"}, "b": {"status": "off_target"}}}
    path = tmp_path / "check.json"
    path.write_text(json.dumps(good))
    assert load_visual_check(path, seeds_path, seeds) == good["checks"]
    path.write_text(json.dumps(good | {"seeds_file": "seeds-v1.json"}))
    with pytest.raises(ValueError, match=r"seeds-v1\.json"):
        load_visual_check(path, seeds_path, seeds)
    path.write_text(json.dumps(good | {"checks": {"a": {"status": "ok"}}}))
    with pytest.raises(ValueError, match="seed ids"):
        load_visual_check(path, seeds_path, seeds)


def test_sample_valid_rows_matches_gather_and_is_reproducible(tmp_path):
    from bench40m.pca import sample_valid_rows
    from earthgrep.testing import make_layer
    from earthgrep_index.layerview import LayerView

    make_layer(tmp_path, level_m=40, size=32, masked_frac=0.4)
    layer = LayerView(tmp_path)
    ids, rows = sample_valid_rows(layer, 500, seed=1, threads=4)
    assert len(ids) == 500
    assert (rows[:, 0] != -128).all()
    np.testing.assert_array_equal(rows, layer.gather(ids))
    np.testing.assert_array_equal(ids, sample_valid_rows(layer, 500, seed=1, threads=2)[0])


def test_sample_valid_rows_handles_almost_fully_masked_tiles(tmp_path):
    # the VM run failed on a tile with very few valid cells: draws must scale with 1 / valid fraction
    import json

    from bench40m.pca import sample_valid_rows
    from earthgrep.layers import tile_paths
    from earthgrep.testing import make_layer
    from earthgrep_index.layerview import LayerView

    make_layer(tmp_path, level_m=40, size=64, masked_frac=0.0)
    npy, js = tile_paths(tmp_path, "10N", "synthetic-0")
    arr = np.load(npy, mmap_mode="r+")
    arr.reshape(-1, 64)[3:] = -128  # 3 valid cells of 4096
    arr.flush()
    meta = json.loads(js.read_text())
    meta["valid_cells"] = 3
    js.write_text(json.dumps(meta))
    layer = LayerView(tmp_path)
    ids, rows = sample_valid_rows(layer, 4000, seed=0, threads=2)
    assert len(ids) == 4000
    assert (rows[:, 0] != -128).all()


def test_basis_files_are_named_by_level():
    from bench40m.pca import RESULTS, basis_files

    assert basis_files(20) == (RESULTS / "pca_moments_l20_2024.npz", RESULTS / "pca_basis_l20_2024.npz")
    assert basis_files(40, 2025) == (RESULTS / "pca_moments_l40_2025.npz", RESULTS / "pca_basis_l40_2025.npz")
