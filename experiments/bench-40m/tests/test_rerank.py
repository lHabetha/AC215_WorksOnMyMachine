import numpy as np

from bench40m import rerank
from earthgrep.testing import make_layer, unit
from earthgrep_index.layerview import LayerView, dequantise_rows


def test_rerank_scores_match_gather_and_merge_pages(tmp_path):
    make_layer(tmp_path, level_m=40, size=48, masked_frac=0.0)
    layer = LayerView(tmp_path)
    q = unit(np.random.default_rng(1).normal(size=64)).astype(np.float32)
    t = np.array([1, 0, 0, 1, 0])
    off = np.array([5, 7, 6, 4, 2000])
    ids, scores, info = rerank.rerank(layer, t, off, q, k=5, threads=2, cold=True)
    asked = (t.astype(np.int64) << 32) | off
    assert set(ids.tolist()) == set(asked.tolist())
    direct = dequantise_rows(layer.gather(asked)) @ q
    np.testing.assert_allclose(np.sort(scores)[::-1], np.sort(direct)[::-1], rtol=1e-5, atol=1e-6)
    assert info["pages"] == 3  # offsets 4..7 of a tile share one 4 KiB page (64 cells), 2000 is another


def test_read_cells_returns_rows_in_the_given_order(tmp_path):
    make_layer(tmp_path, level_m=40, size=48, masked_frac=0.0)
    layer = LayerView(tmp_path)
    t = np.array([1, 0, 1, 0])
    off = np.array([900, 3, 2, 2000])
    rows, info = rerank.read_cells(layer, t, off, threads=2, cold=False)
    np.testing.assert_array_equal(rows, layer.gather((t.astype(np.int64) << 32) | off))
    assert info["cells"] == 4
