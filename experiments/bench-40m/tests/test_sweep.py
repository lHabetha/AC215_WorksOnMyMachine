import numpy as np

from bench40m.sweep import C_VALUES, recall_at, rss_mb


def test_recall_at_counts_the_overlap_of_top_k():
    exact = np.array([1, 2, 3, 4, 5, 6])
    got = np.array([2, 9, 1, 8])
    assert recall_at(got, exact, k=4) == 0.5
    assert recall_at(got, exact, k=2) == 0.5  # top-2 of got (2, 9) vs top-2 exact (1, 2)


def test_c_values_cover_every_y_times_k():
    assert {y * k for k in (100, 1_000, 10_000) for y in (1, 2, 5, 10, 20, 50)} == set(C_VALUES)


def test_rss_is_positive():
    assert rss_mb() > 0
