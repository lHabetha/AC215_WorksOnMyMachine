import numpy as np

from bench40m import landtypes
from bench40m.clusters import cluster_order


def test_examples_are_members_of_their_cluster_and_sizes_add_up():
    rng = np.random.default_rng(0)
    top1 = rng.integers(0, 5, size=1000).astype(np.int32)
    top1[top1 == 4] = 3  # cluster 4 empty
    order = np.empty(1000, np.int64)
    offsets, _ = cluster_order(top1[:, None], 5, out=order)
    rows = landtypes.examples(order, offsets, n=3, seed=7)
    assert [r["cluster"] for r in rows] == [0, 1, 2, 3, 4]
    assert sum(r["size"] for r in rows) == 1000
    assert rows[4]["size"] == 0
    assert rows[4]["ranks"] == []
    for r in rows[:4]:
        assert len(r["ranks"]) == 3
        assert all(top1[x] == r["cluster"] for x in r["ranks"])


def test_examples_are_reproducible_and_take_all_members_of_small_clusters():
    order = np.array([5, 9, 2, 7], np.int64)
    offsets = np.array([0, 1, 4])
    a = landtypes.examples(order, offsets, n=3, seed=1)
    assert a == landtypes.examples(order, offsets, n=3, seed=1)
    assert a[0]["ranks"] == [5]
    assert sorted(a[1]["ranks"]) == [2, 7, 9]
