def test_imports_shared_library_and_native_deps():
    import faiss
    import numba

    from earthgrep.layers import TileMeta
    from earthgrep_index.layerview import LayerView

    assert faiss.IndexScalarQuantizer
    assert numba.njit
    assert TileMeta
    assert LayerView
