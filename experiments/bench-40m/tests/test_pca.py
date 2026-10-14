from pathlib import Path

import numpy as np
import pytest

from bench40m.pca import basis_hash, energy_kept, load_basis, us_average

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
