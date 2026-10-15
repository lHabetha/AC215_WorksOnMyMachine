from pathlib import Path

import numpy as np
import pytest

from bench40m import clusters, ivf, simulate
from bench40m.pca import load_basis
from earthgrep.aef import MASKED
from earthgrep.testing import make_layer, unit
from earthgrep_index.layerview import LayerView, dequantise_rows

MOMENTS = Path(__file__).resolve().parents[1] / "results" / "pca_moments_l40_2024.npz"
NAMES = ("pca16-b4", "pca16-b8", "sign64")


@pytest.fixture(scope="module")
def setup(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("ivf")
    make_layer(tmp / "l40", level_m=40, size=48, n_clusters=6, masked_frac=0.2, seed=11)
    layer = LayerView(tmp / "l40")
    f = np.concatenate(
        [
            dequantise_rows(np.asarray(layer.vectors(t))[np.asarray(layer.vectors(t))[:, 0] != MASKED])
            for t in range(len(layer.tiles))
        ]
    )
    basis, _ = load_basis(MOMENTS)
    ranges = simulate.fit_variant_ranges(layer, basis, n=2000, seed=0)
    x = f / np.linalg.norm(f, axis=1, keepdims=True)
    cents = clusters.train_centroids(x.astype(np.float32), k=20, niter=10, seed=0, hnsw=False)
    top2, _ = clusters.assign(clusters.centroid_index(cents, 256), x, 2)
    return tmp, layer, f, basis, ranges, cents, top2


def _ivf(setup, name, m):
    tmp, layer, _, basis, ranges, cents, top2 = setup
    var = next(v for v in simulate.VARIANTS if v["name"] == name)
    offsets, order = clusters.cluster_order(top2[:, :m], len(cents))
    path = tmp / f"order-{name}-{m}.npy"
    np.save(path, order)
    return var, ivf.build_ivf(layer, var, basis, ranges, cents, top2[:, :m], offsets, path)


@pytest.mark.parametrize("name", NAMES)
def test_byte_lut_scores_equal_approx_scores(setup, name):
    _, _, f, basis, ranges, *_ = setup
    var = next(v for v in simulate.VARIANTS if v["name"] == name)
    q = unit(np.random.default_rng(1).normal(size=64)).astype(np.float32)
    codes = ivf.encode_rows(f, var, basis, ranges)
    got = ivf.lut_scores(codes, ivf.byte_luts(var, q, basis, ranges))
    np.testing.assert_allclose(got, simulate.approx_scores(f, var, basis, ranges, q[None])[:, 0], atol=2e-5)


@pytest.mark.parametrize("name", NAMES)
def test_probing_every_cluster_equals_the_brute_force_top_c(setup, name):
    _, _, f, basis, ranges, cents, _ = setup
    var, index = _ivf(setup, name, 1)
    q = unit(np.random.default_rng(2).normal(size=64)).astype(np.float32)
    ranks, scores, info = ivf.ivf_search(index, q, nprobe=len(cents), c=150)
    brute = simulate.approx_scores(f, var, basis, ranges, q[None])[:, 0]
    np.testing.assert_allclose(np.sort(scores)[::-1], np.sort(brute)[::-1][:150], atol=2e-5)
    np.testing.assert_allclose(brute[ranks], scores, atol=2e-5)
    assert info["cells_scanned"] == len(f)


def test_two_cluster_variant_never_returns_a_rank_twice(setup):
    _, index = _ivf(setup, "pca16-b4", 2)
    q = unit(np.random.default_rng(3).normal(size=64)).astype(np.float32)
    ranks, _, info = ivf.ivf_search(index, q, nprobe=5, c=200)
    assert len(ranks) == len(set(ranks.tolist()))
    assert info["cells_scanned"] > 0


@pytest.mark.parametrize("name", NAMES)
def test_radius_bound_search_is_lossless(setup, name):
    cents = setup[5]
    _, index = _ivf(setup, name, 1)
    for seed in range(4):
        q = unit(np.random.default_rng(10 + seed).normal(size=64)).astype(np.float32)
        _, full_s, _ = ivf.ivf_search(index, q, nprobe=len(cents), c=100)
        _, s, info = ivf.ivf_search_bounded(index, q, c=100)
        np.testing.assert_allclose(np.sort(s), np.sort(full_s), atol=1e-6)
        assert info["clusters_scanned"] <= len(cents)
