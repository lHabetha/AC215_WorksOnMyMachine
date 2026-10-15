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


def test_cluster_order_lists_every_rank_once_per_assignment_stably():
    from bench40m.clusters import cluster_order

    rng = np.random.default_rng(4)
    a = rng.integers(0, 7, size=(1000, 2)).astype(np.int32)
    a[:, 1] = (a[:, 0] + 1 + rng.integers(0, 6, 1000)) % 7  # a second, different cluster per cell
    for m in (1, 2):
        offsets, order = cluster_order(a[:, :m], k=7)
        assert offsets[0] == 0
        assert offsets[-1] == 1000 * m
        np.testing.assert_array_equal(np.bincount(order, minlength=1000), [m] * 1000)
        for c in range(7):
            members = order[offsets[c] : offsets[c + 1]]
            assert (np.diff(members) > 0).all()  # ascending ranks: cluster order keeps spatial order inside
            assert (a[members, :m] == c).any(axis=1).all()


def test_size_stats():
    from bench40m.clusters import size_stats

    offsets = np.concatenate([[0], np.cumsum([1, 1, 2, 96] + [0] * 96)])
    st = size_stats(offsets)
    assert (st["min"], st["max"], st["empty"]) == (0, 96, 96)
    assert st["share_in_largest_1pct"] == 0.96


def test_cluster_work_dir_names_the_level(tmp_path):
    from bench40m.clusters import work_dir

    assert work_dir(tmp_path, 20, 16384) == tmp_path / "work" / "clusters-l20-k16384"
    assert work_dir(tmp_path, 40, 16384) != work_dir(tmp_path, 20, 16384)


def test_a_limited_assignment_never_shares_the_full_layer_directory(tmp_path):
    from bench40m.clusters import work_dir

    assert work_dir(tmp_path, 20, 4096, subset="limit3") == tmp_path / "work" / "clusters-l20-k4096-limit3"
    assert work_dir(tmp_path, 20, 4096, subset="limit3") != work_dir(tmp_path, 20, 4096)


def _layer_and_centroids(tmp_path, ks):
    from bench40m.clusters import _sample, train_centroids
    from earthgrep.testing import make_layer
    from earthgrep_index.layerview import LayerView

    make_layer(tmp_path / "layers" / "2024" / "l40", level_m=40, size=40, masked_frac=0.2, seed=11)
    layer = LayerView(tmp_path / "layers" / "2024" / "l40")
    x = _sample(layer, 2000, 0)
    run = tmp_path / "runs" / "TR"
    run.mkdir(parents=True)
    for k in ks:
        np.save(run / f"centroids-k{k}.npy", train_centroids(x, k, 4, 0, hnsw=False))
    return layer


def test_prepared_chunks_equal_the_serial_loop(tmp_path):
    from bench40m.clusters import _prepared
    from earthgrep.aef import MASKED
    from earthgrep_index.layerview import dequantise_rows

    layer = _layer_and_centroids(tmp_path, [8])
    want = []
    for t in range(len(layer.tiles)):
        v = np.asarray(layer.vectors(t))
        for s in range(0, len(v), 300):
            f = dequantise_rows(v[s : s + 300][v[s : s + 300, 0] != MASKED])
            if len(f):
                want.append(f / np.linalg.norm(f, axis=1, keepdims=True))
    got = list(_prepared(layer, chunk=300, depth=3, threads=2))
    assert len(got) == len(want)
    for a, b in zip(got, want, strict=True):
        np.testing.assert_array_equal(a, b)


def test_several_k_in_one_pass_equal_one_k_at_a_time(tmp_path):
    from bench40m.clusters import assign_layer, work_dir

    layer = _layer_and_centroids(tmp_path, [8, 16])
    both = assign_layer(layer, tmp_path, "TR", [8, 16], ef_search=32)
    assert set(both["k"]) == {"8", "16"}
    together = {k: np.load(work_dir(tmp_path, 40, k) / "top2.npy").copy() for k in (8, 16)}
    for k in (8, 16):
        assign_layer(layer, tmp_path, "TR", [k], ef_search=32)
        np.testing.assert_array_equal(np.load(work_dir(tmp_path, 40, k) / "top2.npy"), together[k])
