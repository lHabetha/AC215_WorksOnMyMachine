import numpy as np

from bench40m import machinefit
from earthgrep.aef import MASKED
from earthgrep.testing import make_layer, unit
from earthgrep_index.layerview import SCALE, LayerView, dequantise_rows


def test_int8_count_equals_numpy_scores_above_threshold():
    rng = np.random.default_rng(0)
    rows = rng.integers(-127, 128, size=(5000, 64)).astype(np.int8)
    q = unit(rng.normal(size=64)).astype(np.float32)
    scores = dequantise_rows(rows) @ q
    srt = np.sort(scores)
    i = 4400 + int(np.argmax(np.diff(srt[4400:4600])))  # a threshold in a gap: summation order cannot flip a cell
    thr = float((srt[i] + srt[i + 1]) / 2)
    starts, ends = machinefit.blocks(len(rows), 333)
    got = machinefit.int8_count(rows, starts, ends, (q * SCALE).astype(np.float32), thr)
    assert int(got.sum()) == int((scores >= thr).sum())


def test_blocks_cover_every_row_once():
    starts, ends = machinefit.blocks(1000, 64)
    assert starts[0] == 0
    assert ends[-1] == 1000
    np.testing.assert_array_equal(starts[1:], ends[:-1])


def test_bandwidth_kernels_compute_what_they_claim():
    a = np.arange(1_000_000, dtype=np.float64)
    b = np.ones_like(a)
    c = np.full_like(a, 2.0)
    assert machinefit.read_sum(a) == a.sum()
    machinefit.copy(a, b)
    np.testing.assert_array_equal(b, a)
    machinefit.triad(b, a, c, 3.0)  # b = a + 3 c
    np.testing.assert_array_equal(b, a + 6.0)


def test_load_valid_rows_keeps_every_valid_cell_in_layer_order(tmp_path):
    make_layer(tmp_path, level_m=40, size=12, masked_frac=0.3, seed=9)
    layer = LayerView(tmp_path)
    got = machinefit.load_valid_rows(layer, threads=2)
    want = np.concatenate([v[v[:, 0] != MASKED] for v in (np.asarray(layer.vectors(t)) for t in range(2))])
    np.testing.assert_array_equal(got, want)
