import numpy as np
import pytest

from bench40m import moments
from bench40m.pca import RESULTS
from earthgrep.aef import DIM, MASKED
from earthgrep.layers import list_tiles
from earthgrep.testing import make_layer


def _float_moments(v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    a = v.astype(np.float64)
    x = (a / 127.5) ** 2 * np.sign(a)  # dataset README formula in float64 (aef.dequantise returns float32)
    return x.sum(0), x.T @ x


def test_int_moments_equal_float64_moments_of_dequantised_cells():
    v = np.random.default_rng(0).integers(-127, 128, size=(5000, DIM)).astype(np.int8)
    m = moments.to_float(moments.int_moments(v))
    s1, s2 = _float_moments(v)
    assert m["n"] == 5000
    np.testing.assert_allclose(m["s1"], s1, rtol=1e-12)
    np.testing.assert_allclose(m["s2"], s2, rtol=1e-12, atol=1e-12)  # the float64 reference rounds; ours is exact


def test_int_moments_are_exact_integers_at_the_largest_values():
    # w = sign(v) v^2 is an integer, so the float64 matmul is exact while sums stay below 2**53
    v = np.where(np.random.default_rng(1).random((3000, DIM)) < 0.5, -127, 127).astype(np.int8)
    m = moments.int_moments(v)
    w = [[int(a) * abs(int(a)) for a in row] for row in v[:, :3]]
    assert int(m["s2"][0, 1]) == sum(r[0] * r[1] for r in w)
    assert int(m["s1"][2]) == sum(r[2] for r in w)
    assert m["s2"].dtype == np.int64


def test_histogram_counts_raw_values_in_int8_order():
    v = np.zeros((10, DIM), np.int8)
    v[:3, 5] = -127
    h = moments.to_float(moments.int_moments(v))["hist"]
    assert h.shape == (DIM, 256)
    assert h[5, -127 + 128] == 3
    assert h[5, 128] == 7
    assert h.sum() == 10 * DIM


def test_tile_moments_skip_masked_cells_and_ignore_chunking(tmp_path):
    make_layer(tmp_path / "l20", level_m=20, size=40, masked_frac=0.3, seed=2)
    meta = list_tiles(tmp_path / "l20")[0]
    a = moments.tile_moments(tmp_path / "l20", meta, chunk=97)
    b = moments.tile_moments(tmp_path / "l20", meta, chunk=10_000)
    assert a["n"] == meta.valid_cells
    for key in ("s1", "s2", "hist"):
        np.testing.assert_array_equal(a[key], b[key])
    v = np.load(tmp_path / "l20" / meta.zone / f"{meta.tile_id}.npy").reshape(-1, DIM)
    ref = moments.int_moments(v[v[:, 0] != MASKED])
    np.testing.assert_array_equal(a["s2"], ref["s2"])


def test_accumulate_saves_per_tile_and_resumes(tmp_path, monkeypatch):
    make_layer(tmp_path / "l20", level_m=20, size=24, seed=3)
    work = tmp_path / "work"
    done = moments.accumulate(tmp_path / "l20", work, workers=2)
    assert done == 2
    total = moments.total(tmp_path / "l20", work)
    assert total["tiles"] == 2
    assert total["n"] == sum(t.valid_cells for t in list_tiles(tmp_path / "l20"))

    def boom(*a, **k):
        raise AssertionError("finished tiles must not be read again")

    monkeypatch.setattr(moments, "tile_moments", boom)
    assert moments.accumulate(tmp_path / "l20", work, workers=2) == 0


def test_total_refuses_a_tile_without_moments(tmp_path):
    make_layer(tmp_path / "l20", level_m=20, size=24, seed=4)
    with pytest.raises(FileNotFoundError, match="synthetic-0"):
        moments.total(tmp_path / "l20", tmp_path / "work")


def test_spectrum_of_the_l40_moments_matches_the_pca_run():
    # experiments/first-tests pca_f4: k for 90/95/99 % uncentered = 24/32/48, centered 26/34/50
    z = np.load(RESULTS / "pca_moments_l40_2024.npz")
    sp = moments.spectrum({"n": int(z["n"]), "s1": z["s1"], "s2": z["s2"]})
    assert {p: sp["uncentered"]["k"][p] for p in ("90%", "95%", "99%")} == {"90%": 24, "95%": 32, "99%": 48}
    assert {p: sp["centered"]["k"][p] for p in ("90%", "95%", "99%")} == {"90%": 26, "95%": 34, "99%": 50}
    assert abs(sp["trace_M"] - 1) < 1e-3


def test_basis_energy_on_own_moments_equals_spectrum():
    z = np.load(RESULTS / "pca_moments_l40_2024.npz")
    m = z["s2"] / int(z["n"])
    eig, vec = np.linalg.eigh(m)
    vec = vec[:, ::-1]
    kept = moments.basis_energy(m, vec, [16, 32])
    cum = np.cumsum(eig[::-1]) / eig.sum()
    np.testing.assert_allclose(kept, [cum[15], cum[31]], rtol=1e-12)


def test_a_failed_or_unfinished_ingest_is_refused(tmp_path):
    exit_file = tmp_path / "ingest.exit"
    exit_file.write_text("0\n")
    moments.require_success(exit_file)
    exit_file.write_text("1\n")
    with pytest.raises(RuntimeError, match="exit code 1"):
        moments.require_success(exit_file)
    exit_file.write_text("")
    with pytest.raises(RuntimeError, match="exit code"):
        moments.require_success(exit_file)


def test_total_of_an_empty_layer_raises(tmp_path):
    (tmp_path / "l20").mkdir()
    with pytest.raises(FileNotFoundError, match="no tiles"):
        moments.total(tmp_path / "l20", tmp_path / "work")
