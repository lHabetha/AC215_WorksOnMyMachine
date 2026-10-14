import faiss
import numba
import numpy as np

from earthgrep.layers import TileMeta
from earthgrep_index.layerview import LayerView


def test_numba_compiles_and_runs():
    @numba.njit(cache=False)
    def total(a):
        s = 0.0
        for v in a:
            s += v
        return s

    assert total(np.arange(10, dtype=np.float64)) == 45.0


def test_faiss_sq4_inner_product_search_runs():
    rng = np.random.default_rng(0)
    x = rng.standard_normal((10, 8)).astype(np.float32)
    index = faiss.IndexScalarQuantizer(8, faiss.ScalarQuantizer.QT_4bit, faiss.METRIC_INNER_PRODUCT)
    index.train(x)
    index.add(x)
    _, ids = index.search(x[:2], 3)
    assert ids.shape == (2, 3)
    assert (ids >= 0).all()


def test_shared_library_imports():
    assert TileMeta.__name__ == "TileMeta"
    assert LayerView.__name__ == "LayerView"
