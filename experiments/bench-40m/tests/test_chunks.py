import numpy as np

from bench40m.chunks import prefetched
from earthgrep.aef import MASKED
from earthgrep.testing import make_layer
from earthgrep_index.layerview import LayerView, dequantise_rows


def test_prefetched_chunks_equal_the_serial_loop_in_rank_order(tmp_path):
    make_layer(tmp_path, level_m=40, size=40, masked_frac=0.3, seed=12)
    layer = LayerView(tmp_path)
    want = []
    for t in range(len(layer.tiles)):
        v = np.asarray(layer.vectors(t))
        for s in range(0, len(v), 300):
            b = v[s : s + 300]
            f = dequantise_rows(b[b[:, 0] != MASKED])
            if len(f):
                want.append(f * 2)
    got = list(prefetched(layer, lambda f: f * 2, chunk=300, depth=3, threads=2))
    assert len(got) == len(want)
    for a, b in zip(got, want, strict=True):
        np.testing.assert_array_equal(a, b)
