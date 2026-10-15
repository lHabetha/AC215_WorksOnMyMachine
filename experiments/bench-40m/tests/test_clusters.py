import numpy as np

from bench40m.clusters import agreement, assign, centroid_index, train_centroids
from earthgrep.testing import unit


def _blobs(n_centres=8, per=400, noise=0.05, seed=0):
    rng = np.random.default_rng(seed)
    centres = unit(rng.normal(size=(n_centres, 64)))
    labels = np.repeat(np.arange(n_centres), per)
    x = unit(centres[labels] + noise * rng.normal(size=(len(labels), 64))).astype(np.float32)
    return x, labels


def test_spherical_kmeans_clusters_never_mix_separated_blobs():
    # FAISS seeds k-means with k random points and Lloyd iterations never move a centroid into an empty region, so a
    # blob without a seed stays merged (measured: k = 16 left one of 8 blobs unseeded, as faiss.Kmeans does). With
    # k = 64 the chance a blob gets no seed is ~(7/8)^64; every found cluster must then lie inside one blob.
    x, labels = _blobs()
    cents = train_centroids(x, k=64, niter=20, seed=0, hnsw=False)
    np.testing.assert_allclose(np.linalg.norm(cents, axis=1), 1, atol=1e-5)
    got = (x @ cents.T).argmax(1)
    purity = sum(np.bincount(labels[got == c]).max() for c in np.unique(got)) / len(x)
    assert purity >= 0.99


def test_hnsw_training_and_assignment_agree_with_bruteforce():
    rng = np.random.default_rng(1)
    cents = unit(rng.normal(size=(2000, 64))).astype(np.float32)
    x = unit(rng.normal(size=(5000, 64))).astype(np.float32)
    index = centroid_index(cents, ef_search=128)
    assert agreement(index, cents, x) >= 0.99
    xb, _ = _blobs(seed=2)
    assert train_centroids(xb, k=8, niter=10, seed=0, hnsw=True).shape == (8, 64)


def test_assign_returns_the_two_nearest_distinct_centroids_in_order():
    rng = np.random.default_rng(3)
    cents = unit(rng.normal(size=(300, 64))).astype(np.float32)
    x = unit(rng.normal(size=(200, 64))).astype(np.float32)
    ids, scores = assign(centroid_index(cents, ef_search=256), x, n_nearest=2)
    assert ids.dtype == np.int32
    assert ids.shape == (200, 2)
    assert (ids[:, 0] != ids[:, 1]).all()
    assert (scores[:, 0] >= scores[:, 1]).all()
    brute = np.argsort(-(x @ cents.T), axis=1)[:, :2]
    assert (ids == brute).mean() >= 0.99
