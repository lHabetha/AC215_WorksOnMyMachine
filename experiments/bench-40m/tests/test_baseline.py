import numpy as np

from bench40m import baseline
from earthgrep.testing import unit
from earthgrep_index.layerview import SCALE, dequantise_rows


def _data(n=20_000, seed=0):
    rng = np.random.default_rng(seed)
    rows = rng.integers(-127, 128, size=(n, 64)).astype(np.int8)
    q = unit(rng.normal(size=64)).astype(np.float32)
    return rows, q, dequantise_rows(rows) @ q


def _gap_c(scores, near):
    """A c near `near` with a clear gap after the c-th score, so float summation order cannot change the set."""
    s = np.sort(scores)[::-1]
    return near + int(np.argmax(s[near : near + 50] - s[near + 1 : near + 51])) + 1


def test_int8_top_returns_the_exact_top_c_in_score_order():
    rows, q, scores = _data()
    c = _gap_c(scores, 137)
    ranks, got = baseline.int8_top(rows, (q * SCALE).astype(np.float32), c, block=999)
    want = np.argsort(-scores, kind="stable")[:c]
    assert set(ranks.tolist()) == set(want.tolist())
    np.testing.assert_allclose(got, scores[ranks], atol=1e-5)
    assert np.all(np.diff(got) <= 0)


def test_int8_top_with_c_beyond_n_returns_every_row():
    rows, q, _ = _data(n=500)
    ranks, _ = baseline.int8_top(rows, (q * SCALE).astype(np.float32), 10_000, block=64)
    assert sorted(ranks.tolist()) == list(range(500))


def test_int8_top_on_identical_rows_breaks_ties_by_rank():
    rows = np.tile(np.arange(64, dtype=np.int8), (300, 1))
    q = np.ones(64, np.float32) * SCALE
    ranks, _ = baseline.int8_top(rows, q, 10, block=50)
    assert ranks.tolist() == list(range(10))


def test_int8_top_on_unit_vectors_selects_an_interior_bin():
    # real AEF cells are quantised unit vectors: scores lie in [-1, 1], so the c-th score falls inside the histogram
    from earthgrep.aef import quantise

    rng = np.random.default_rng(3)
    rows = quantise(unit(rng.normal(size=(30_000, 64))))
    q = unit(rng.normal(size=64)).astype(np.float32)
    scores = dequantise_rows(rows) @ q
    c = _gap_c(scores, 500)
    assert -1.0 < np.sort(scores)[::-1][c - 1] < 1.0
    for block in (77, 4096, 1 << 18):
        buf = np.empty(len(rows), np.float32)
        ranks, _ = baseline.int8_top(rows, (q * SCALE).astype(np.float32), c, block=block, scores=buf)
        assert set(ranks.tolist()) == set(np.argsort(-scores, kind="stable")[:c].tolist())
