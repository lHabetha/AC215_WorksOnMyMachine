from pathlib import Path

import numpy as np

from bench40m import exact, firstpass, rerank, simulate
from bench40m.pca import load_basis
from bench40m.topk import expected_recall
from earthgrep.aef import MASKED
from earthgrep.testing import make_layer, unit
from earthgrep_index.layerview import LayerView, dequantise_rows, internal_ids, split_ids

MOMENTS = Path(__file__).resolve().parents[1] / "results" / "pca_moments_l40_2024.npz"


def _layer(tmp_path, size=48, seed=7):
    make_layer(tmp_path / "l40", level_m=40, size=size, masked_frac=0.2, seed=seed)
    return LayerView(tmp_path / "l40")


def _valid_ids(layer):
    return np.concatenate(
        [internal_ids(t, np.flatnonzero(np.asarray(layer.vectors(t))[:, 0] != MASKED)) for t in range(len(layer.tiles))]
    )


def test_rank_to_cell_roundtrip(tmp_path):
    layer = _layer(tmp_path)
    vi = firstpass.valid_index(layer)
    ids = _valid_ids(layer)
    assert vi["tile_start"][-1] == len(ids)
    t, off = firstpass.rank_to_cell(vi, np.arange(len(ids))[::-1].copy())
    np.testing.assert_array_equal((t.astype(np.int64) << 32) | off, ids[::-1])


def test_rerank_of_all_cells_equals_the_exact_scan(tmp_path):
    layer = _layer(tmp_path)
    q = unit(np.random.default_rng(3).normal(size=(1, 64))).astype(np.float32)
    ref = exact.exact_scan(layer, q, top_n=100, bins=exact.BINS, workers=1, shard_dir=tmp_path / "ex", chunk=500)
    t, off = split_ids(_valid_ids(layer))
    ids, scores, info = rerank.rerank(layer, t, off, q[0], k=100, threads=4, cold=True)
    np.testing.assert_array_equal(ids, ref["ids"][0])
    np.testing.assert_array_equal(scores, ref["scores"][0])
    assert info["cells"] == len(t)


def test_faiss_sq_search_plus_rerank_matches_simulated_recall(tmp_path):
    layer = _layer(tmp_path, size=48)
    q = unit(np.random.default_rng(4).normal(size=(2, 64))).astype(np.float32)
    ex = exact.exact_scan(layer, q, top_n=200, bins=exact.BINS, workers=1, shard_dir=tmp_path / "ex", chunk=500)
    basis, _ = load_basis(MOMENTS)
    ranges = simulate.fit_variant_ranges(layer, basis, n=2000, seed=0)
    vi = firstpass.valid_index(layer)
    for name in ("pca16-b4", "pca24-b8"):
        var = next(v for v in simulate.VARIANTS if v["name"] == name)
        index = firstpass.build_sq(layer, basis, var, ranges, shards=2)
        sim = simulate.simulate(
            layer,
            q,
            ex["ids"],
            [var],
            basis,
            ranges,
            c_max=300,
            workers=1,
            shard_dir=tmp_path / f"sim-{name}",
            chunk=1000,
        )
        for j in range(2):
            for c in (50, 150):
                ranks, _ = firstpass.search(index, firstpass.query_for(var, basis, q[j]), c)
                t, off = firstpass.rank_to_cell(vi, ranks)
                ids, _, _ = rerank.rerank(layer, t, off, q[j], k=50, threads=2, cold=False)
                real = len(set(ids.tolist()) & set(ex["ids"][j][:50].tolist())) / 50
                expect = expected_recall(
                    sim["approx_at_exact"][0, j],
                    sim["approx_top"][0, j],
                    50,
                    c,
                    sim["n_valid"],
                    int(sim["extra_eq"][0, j]),
                )
                assert abs(real - expect) <= 0.02 + 1e-9, (name, j, c, real, expect)


def test_sign_search_returns_the_top_c_sign_scores(tmp_path):
    layer = _layer(tmp_path)
    vi = firstpass.valid_index(layer)
    codes = firstpass.build_sign(layer)
    q = unit(np.random.default_rng(5).normal(size=64)).astype(np.float32)
    ranks, scores = firstpass.sign_search(codes, q, 120)
    f = np.concatenate(
        [
            dequantise_rows(np.asarray(layer.vectors(t))[np.asarray(layer.vectors(t))[:, 0] != MASKED])
            for t in range(len(layer.tiles))
        ]
    )
    dense = np.where(f > 0, 1.0, -1.0).astype(np.float32) @ q
    np.testing.assert_allclose(np.sort(scores)[::-1], np.sort(dense)[::-1][:120], atol=1e-5)
    np.testing.assert_allclose(dense[ranks], scores, atol=1e-5)
    assert len(set(ranks.tolist())) == 120
    assert vi["tile_start"][-1] == len(codes)
