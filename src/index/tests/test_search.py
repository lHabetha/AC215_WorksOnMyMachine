import numpy as np
import pytest

from earthgrep.aef import dequantise
from earthgrep.layers import masked_rows
from earthgrep.testing import unit
from earthgrep_index import ann
from earthgrep_index.exact import ExactIndex
from earthgrep_index.layerview import LayerView, split_ids

FACTORY = "IVF{nlist},PQ16"


def _brute_force(layer: LayerView, q: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Independent reference: dequantise everything with the README formula and score."""
    scores, ids = [], []
    for t in range(len(layer.tiles)):
        v = np.asarray(layer.vectors(t))
        s = dequantise(v) @ q
        s[masked_rows(v)] = -np.inf
        scores.append(s)
        ids.append((np.int64(t) << 32) | np.arange(len(v)))
    return np.concatenate(ids), np.concatenate(scores)


def test_exact_matches_brute_force(layer_dir):
    layer = LayerView(layer_dir)
    q = unit(np.random.default_rng(1).normal(size=64)).astype(np.float32)
    hits = ExactIndex(layer, workers=2).search(q, 50)
    ids, scores = _brute_force(layer, q)
    order = np.argsort(-scores)[:50]
    np.testing.assert_allclose(hits.scores, scores[order], rtol=1e-5)
    assert set(hits.ids) == set(ids[order])


def test_exact_never_returns_masked_cells(layer_dir):
    layer = LayerView(layer_dir)
    hits = ExactIndex(layer).search(unit(np.ones(64, np.float32)), layer.n_valid + 100)
    assert len(hits.ids) == layer.n_valid
    tiles, offs = split_ids(hits.ids)
    for t, o in zip(tiles, offs, strict=True):
        assert not masked_rows(layer.vectors(int(t))[[o]])[0]


def test_self_query_finds_itself(layer_dir):
    layer = LayerView(layer_dir)
    some = int((np.int64(1) << 32) | layer.valid_offsets(1)[7])
    q = unit(dequantise(layer.gather(np.array([some])))[0])
    assert some in ExactIndex(layer).search(q, 5).ids


def test_faiss_with_rerank_recovers_exact_top_k(layer_dir, tmp_path):
    layer = LayerView(layer_dir)
    out = tmp_path / "idx"
    manifest = ann.build(layer, out, FACTORY)
    assert set(manifest["zones"]) == {"10N", "11N"}
    assert sum(z["n"] for z in manifest["zones"].values()) == layer.n_valid
    q = unit(np.random.default_rng(2).normal(size=64)).astype(np.float32)
    exact = ExactIndex(layer).search(q, 20)
    nlist = max(ann.auto_nlist(z["n"]) for z in manifest["zones"].values())
    approx = ann.FaissIndex(layer, out, nprobe=nlist, rerank=20).search(q, 20)  # nprobe = all lists
    assert set(approx.ids) == set(exact.ids)


def test_faiss_refuses_other_tiles(layer_dir, tmp_path):
    layer = LayerView(layer_dir)
    out = tmp_path / "idx"
    ann.build(layer, out, FACTORY)
    layer.tiles = layer.tiles[:1]
    with pytest.raises(ValueError, match="different set of tiles"):
        ann.FaissIndex(layer, out)


def test_conversions_and_locate(layer_dir):
    layer = LayerView(layer_dir)
    some = np.array([(np.int64(0) << 32) | 100, (np.int64(1) << 32) | 5])
    lat, lon = layer.latlon(some)
    assert layer.locate(float(lat[0]), float(lon[0])) == some[0]
    assert layer.locate(float(lat[1]), float(lon[1])) == some[1]
    assert len(set(layer.cell_ids(some))) == 2


def test_layerview_subset(layer_dir):
    assert [t.zone for t in LayerView(layer_dir, ["synthetic-1"]).tiles] == ["11N"]
    with pytest.raises(FileNotFoundError, match="subset"):
        LayerView(layer_dir, ["nope"])


def test_hnsw_quantizer_search_breadth_follows_nprobe(layer_dir, tmp_path):
    import faiss

    layer = LayerView(layer_dir)
    out = tmp_path / "idx"
    ann.build(layer, out, "IVF64_HNSW32,PQ16")
    idx = ann.FaissIndex(layer, out, nprobe=300, rerank=10)
    idx.search(unit(np.ones(64, np.float32)), 5)
    for index in idx.indexes.values():
        q = faiss.downcast_index(faiss.extract_index_ivf(index).quantizer)
        assert isinstance(q, faiss.IndexHNSW)
        assert q.hnsw.efSearch == 300


@pytest.mark.parametrize("mmap", [False, True])
def test_faiss_region_search_matches_exact_region_scan(layer_dir, tmp_path, mmap):
    layer = LayerView(layer_dir)
    out = tmp_path / "idx"
    manifest = ann.build(layer, out, FACTORY)
    nlist = max(ann.auto_nlist(z["n"]) for z in manifest["zones"].values())
    idx = ann.FaissIndex(layer, out, nprobe=nlist, rerank=20, mmap=mmap)
    q = unit(np.random.default_rng(3).normal(size=64)).astype(np.float32)
    for region in ([0], [len(layer.tiles) - 1], list(range(len(layer.tiles)))):
        approx = idx.search(q, 20, region)
        exact = ExactIndex(layer).search(q, 20, region)
        assert set(split_ids(approx.ids)[0].tolist()) <= set(region)
        assert set(approx.ids) == set(exact.ids)


def test_region_selector_merges_consecutive_tiles():
    sel, keep = ann.region_selector([5, 3, 4, 9])
    ids = [(t << 32) | 7 for t in range(12)]
    member = [t for t, i in zip(range(12), ids, strict=True) if sel.is_member(i)]  # ty: ignore[unresolved-attribute]
    assert member == [3, 4, 5, 9]
    assert len(keep) == 3  # two ranges and one OR
