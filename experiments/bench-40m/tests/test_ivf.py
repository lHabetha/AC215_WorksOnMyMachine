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


def test_two_cluster_variant_with_all_clusters_equals_brute_force(setup):
    _, _, f, basis, ranges, cents, _ = setup
    var, index = _ivf(setup, "pca16-b4", 2)
    q = unit(np.random.default_rng(4).normal(size=64)).astype(np.float32)
    ranks, scores, _ = ivf.ivf_search(index, q, nprobe=len(cents), c=150)
    brute = simulate.approx_scores(f, var, basis, ranges, q[None])[:, 0]
    np.testing.assert_allclose(np.sort(scores)[::-1], np.sort(brute)[::-1][:150], atol=2e-5)
    assert len(set(ranks.tolist())) == 150


def test_radius_bound_stops_early_on_well_separated_clusters(tmp_path):
    # a layer whose cells form tight, distant clusters: the bound must prune most clusters for a query near one
    from earthgrep.aef import quantise
    from earthgrep.layers import TileMeta, write_tile

    rng = np.random.default_rng(5)
    centres = unit(rng.normal(size=(30, 64)))
    labels = rng.integers(30, size=64 * 64)
    data = quantise(unit(centres[labels] + 0.02 * rng.normal(size=(64 * 64, 64)))).reshape(64, 64, 64)
    write_tile(
        tmp_path,
        TileMeta("t", 2024, 40, 32611, "11N", (40.0, 0, 400_160.0, 0, 40.0, 3_920_000.0), 64, 64, 64 * 64, "x"),
        data,
    )
    layer = LayerView(tmp_path)
    basis, _ = load_basis(MOMENTS)
    ranges = simulate.fit_variant_ranges(layer, basis, n=2000, seed=0)
    f = dequantise_rows(np.asarray(layer.vectors(0)))
    x = f / np.linalg.norm(f, axis=1, keepdims=True)
    cents = clusters.train_centroids(x.astype(np.float32), k=30, niter=10, seed=0, hnsw=False)
    top2, _ = clusters.assign(clusters.centroid_index(cents, 256), x, 2)
    offsets, order = clusters.cluster_order(top2[:, :1], 30)
    np.save(tmp_path / "order.npy", order)
    var = next(v for v in simulate.VARIANTS if v["name"] == "pca32-b8")
    index = ivf.build_ivf(layer, var, basis, ranges, cents, top2[:, :1], offsets, tmp_path / "order.npy")
    q = unit(centres[3]).astype(np.float32)
    full_r, full_s, _ = ivf.ivf_search(index, q, nprobe=30, c=20)
    r, s, info = ivf.ivf_search_bounded(index, q, c=20)
    assert info["clusters_scanned"] < 30
    np.testing.assert_allclose(np.sort(s), np.sort(full_s), atol=1e-6)
    assert set(r.tolist()) == set(full_r.tolist())


def test_scan_top_splits_a_large_cluster_and_returns_exactly_c(setup):
    basis, ranges = setup[3], setup[4]
    var, index = _ivf(setup, "pca16-b8", 1)
    q = unit(np.random.default_rng(6).normal(size=64)).astype(np.float32)
    lut = ivf.byte_luts(var, q, basis, ranges)
    n = len(index["codes"])
    pos, sc = ivf.scan_top(index["codes"], np.array([0]), np.array([n]), lut, 77, block=100)
    assert len(pos) == 77
    np.testing.assert_allclose(np.sort(sc)[::-1], np.sort(ivf.lut_scores(index["codes"], lut))[::-1][:77], atol=1e-6)


def test_build_ivf_refuses_an_order_file_of_another_size(setup, tmp_path):
    _, layer, _, basis, ranges, cents, top2 = setup
    var = next(v for v in simulate.VARIANTS if v["name"] == "pca16-b4")
    offsets, order = clusters.cluster_order(top2[:, :1], len(cents))
    np.save(tmp_path / "short.npy", order[:-1])
    with pytest.raises(ValueError, match="order"):
        ivf.build_ivf(layer, var, basis, ranges, cents, top2[:, :1], offsets, tmp_path / "short.npy")


def test_cluster_bounds_equal_a_plain_numpy_computation():
    from bench40m.ivf import _decoded, cluster_bounds

    var = {"name": "sign64", "basis": "sign", "k": 64, "bits": 1}
    codes = np.random.default_rng(4).integers(0, 256, size=(500, 8), dtype=np.uint8)
    offsets = np.array([0, 120, 120, 500])  # one empty cluster
    mu, radius = cluster_bounds(codes, offsets, var, {})
    for c in (0, 2):
        x = _decoded(codes[offsets[c] : offsets[c + 1]], var, {})
        np.testing.assert_allclose(mu[c], x.mean(axis=0), atol=1e-6)
        assert abs(radius[c] - np.sqrt(((x - mu[c]) ** 2).sum(axis=1)).max()) < 1e-5
    assert radius[1] == 0


def test_cluster_bounds_of_4bit_pca_codes_equal_a_plain_numpy_computation():
    from bench40m.ivf import _decoded, cluster_bounds

    var = {"name": "pca6-b4", "basis": "pca", "k": 6, "bits": 4}
    ranges = {
        "pca_lo": np.linspace(-1, -0.5, 64).astype(np.float32),
        "pca_hi": np.linspace(0.5, 1, 64).astype(np.float32),
    }
    codes = np.random.default_rng(5).integers(0, 256, size=(400, 3), dtype=np.uint8)
    offsets = np.array([0, 1, 250, 400])
    mu, radius = cluster_bounds(codes, offsets, var, ranges)
    for c in range(3):
        x = _decoded(codes[offsets[c] : offsets[c + 1]], var, ranges)
        np.testing.assert_allclose(mu[c], x.mean(axis=0), atol=1e-5)
        assert abs(radius[c] - np.sqrt(((x - mu[c]) ** 2).sum(axis=1)).max()) < 1e-4


@pytest.mark.parametrize(("k", "bits"), [(7, 8), (5, 4)])
def test_cluster_bounds_cover_every_row_for_8bit_and_odd_k(k, bits):
    from bench40m.ivf import _decoded, cluster_bounds

    var = {"name": f"pca{k}-b{bits}", "basis": "pca", "k": k, "bits": bits}
    ranges = {
        "pca_lo": np.linspace(-1, -0.5, 64).astype(np.float32),
        "pca_hi": np.linspace(0.5, 1, 64).astype(np.float32),
    }
    nbytes = k if bits == 8 else (k + 1) // 2
    codes = np.random.default_rng(k).integers(0, 256, size=(300, nbytes), dtype=np.uint8)
    offsets = np.array([0, 100, 300])
    mu, radius = cluster_bounds(codes, offsets, var, ranges)
    for c in range(2):
        x = _decoded(codes[offsets[c] : offsets[c + 1]], var, ranges)
        np.testing.assert_allclose(mu[c], x.mean(axis=0), atol=1e-5)
        assert radius[c] >= np.sqrt(((x - mu[c]) ** 2).sum(axis=1)).max()  # an upper bound, never below
