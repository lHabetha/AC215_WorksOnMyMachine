import numpy as np
import pytest

from bench40m.topk import expected_recall, merge_top, merge_top_scores, merge_top_scores_ties


def _stream(scores, chunks, c, with_ids=True):
    ids_all = np.arange(len(scores), dtype=np.int64)
    best_i, best_s = np.empty(0, np.int64), np.empty(0, np.float32)
    best = np.empty(0, np.float32)
    for part in np.array_split(np.arange(len(scores)), chunks):
        if with_ids:
            best_i, best_s = merge_top(best_i, best_s, ids_all[part], scores[part], c)
        else:
            best = merge_top_scores(best, scores[part], c)
    return (best_i, best_s) if with_ids else best


def test_merge_top_matches_argsort():
    s = np.random.default_rng(0).standard_normal(100_000).astype(np.float32)
    ids, top = _stream(s, 37, 1000)
    ref = np.argsort(-s, kind="stable")[:1000]
    np.testing.assert_array_equal(ids, ref)
    np.testing.assert_array_equal(top, s[ref])


def test_merge_top_breaks_ties_by_smaller_id():
    s = np.array([1, 2, 2, 2, 0], np.float32)
    ids, top = _stream(s, 3, 2)
    np.testing.assert_array_equal(ids, [1, 2])
    np.testing.assert_array_equal(top, [2, 2])


def test_merge_top_c_larger_than_n():
    s = np.random.default_rng(1).standard_normal(50).astype(np.float32)
    ids, top = _stream(s, 4, 100)
    assert len(ids) == 50
    assert np.all(np.diff(top) <= 0)


def test_merge_top_scores_matches_sort_and_filters_before_partition():
    s = np.random.default_rng(2).standard_normal(200_000).astype(np.float32)
    top = _stream(s, 50, 5000, with_ids=False)
    np.testing.assert_array_equal(top, np.sort(s)[::-1][:5000])
    full = np.sort(s)[::-1][:10]
    # a chunk entirely below the running c-th score leaves the buffer untouched (same object: no re-partition)
    assert merge_top_scores(full, full - 100, 10) is full


def _bruteforce_recall(exact, approx, k, c):
    top_exact = set(np.argsort(-exact, kind="stable")[:k])
    top_approx = set(np.argsort(-approx, kind="stable")[:c])
    return len(top_exact & top_approx) / k


def test_expected_recall_equals_bruteforce_without_ties():
    rng = np.random.default_rng(3)
    exact = rng.standard_normal(20_000)
    approx = exact + 0.3 * rng.standard_normal(20_000)
    order = np.argsort(-exact, kind="stable")
    approx_top = np.sort(approx)[::-1][:5000]
    for k, c in [(10, 10), (10, 100), (100, 500), (100, 5000)]:
        got = expected_recall(approx[order[:k]], approx_top, k, c, n_total=20_000)
        assert got == pytest.approx(_bruteforce_recall(exact, approx, k, c))


def test_expected_recall_with_ties():
    # C = 4: one cell above the threshold 5, six tied at 5 compete for 3 slots; 2 of the tied are in the exact top-4.
    approx = np.array([9, 5, 5, 1, 5, 5, 5, 5, 0, 0], np.float32)
    approx_at_exact = approx[[0, 1, 2, 3]]  # exact top-4 = cells 0..3
    approx_top = np.sort(approx)[::-1]
    got = expected_recall(approx_at_exact, approx_top, k=4, c=4, n_total=10)
    assert got == pytest.approx((1 + 2 * (3 / 6)) / 4)
    # C = 8: the seven cells above 1 and the only cell at 1 are all candidates.
    assert expected_recall(approx_at_exact, approx_top, k=4, c=8, n_total=10) == pytest.approx(1.0)


def test_expected_recall_c_ge_n_is_one():
    approx = np.array([3, 2, 1], np.float32)
    assert expected_recall(approx[[2]], np.sort(approx)[::-1], k=1, c=3, n_total=3) == 1.0


def test_merge_top_scores_ties_counts_equal_cells_outside_the_list():
    rng = np.random.default_rng(5)
    s = rng.integers(0, 40, 50_000).astype(np.float32)  # coarse scores: heavy ties, as with 4-bit or sign codes
    top, extra = np.empty(0, np.float32), 0
    for part in np.array_split(s, 23):
        top, extra = merge_top_scores_ties(top, extra, part, 1000)
    ref = np.sort(s)[::-1]
    np.testing.assert_array_equal(top, ref[:1000])
    assert extra == int((ref[1000:] == ref[999]).sum())


def test_expected_recall_with_ties_beyond_the_kept_list():
    # 10 cells: one at 3, eight at 2, one at 1; only the top 4 are kept, so 5 tied cells lie outside (extra = 5)
    approx = np.array([3, 2, 2, 2, 2, 2, 2, 2, 2, 1], np.float32)
    top, extra = approx[:4], 5
    a = np.array([2.0], np.float32)  # the one exact top cell has an approximate score in the tie
    # C = 3: 1 cell above the tie, 8 tied cells compete for 2 slots
    assert expected_recall(a, top, k=1, c=3, n_total=10, extra_eq=extra) == pytest.approx(2 / 8)


def test_merge_top_keeps_smaller_id_tied_at_the_threshold_from_a_later_chunk():
    ids, _ = merge_top(
        np.array([5, 7], np.int64),
        np.array([2.0, 1.0], np.float32),
        np.array([3], np.int64),
        np.array([1.0], np.float32),
        2,
    )
    np.testing.assert_array_equal(ids, [5, 3])


def test_expected_recall_needs_c_scores():
    with pytest.raises(ValueError, match="top 4"):
        expected_recall(np.array([3.0], np.float32), np.array([3, 2, 1], np.float32), k=1, c=4, n_total=10)


def test_expected_recall_rejects_short_exact_list_and_bad_c():
    top = np.sort(np.random.default_rng(0).standard_normal(50).astype(np.float32))[::-1]
    with pytest.raises(ValueError, match="exact"):
        expected_recall(top[:5], top, k=10, c=20, n_total=100)
    with pytest.raises(ValueError, match="c must"):
        expected_recall(top[:5], top, k=5, c=0, n_total=100)


def test_merge_top_scores_ties_unsorted_keeps_the_same_multiset_and_ties():
    rng = np.random.default_rng(6)
    s = rng.integers(0, 40, 50_000).astype(np.float32)
    top_s, ex_s = np.empty(0, np.float32), 0
    top_u, ex_u = np.empty(0, np.float32), 0
    for part in np.array_split(s, 17):
        top_s, ex_s = merge_top_scores_ties(top_s, ex_s, part, 1000)
        top_u, ex_u = merge_top_scores_ties(top_u, ex_u, part, 1000, sort=False)
    np.testing.assert_array_equal(np.sort(top_u)[::-1], top_s)
    assert ex_u == ex_s
