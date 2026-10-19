import numpy as np
import pytest

from bench40m import exact
from earthgrep.aef import MASKED, dequantise
from earthgrep.testing import make_layer, unit
from earthgrep_index.layerview import LayerView, internal_ids

BINS = np.linspace(-1.0, 1.0, 201)


def _bruteforce(layer: LayerView, q: np.ndarray, top_n: int):
    ids, vecs = [], []
    for t in range(len(layer.tiles)):
        v = np.asarray(layer.vectors(t))
        ok = np.flatnonzero(v[:, 0] != MASKED)
        ids.append(internal_ids(t, ok))
        vecs.append(dequantise(v[ok]))
    ids, vecs = np.concatenate(ids), np.concatenate(vecs)
    s = vecs @ q.T
    out = []
    for j in range(len(q)):
        order = np.lexsort((ids, -s[:, j]))[:top_n]
        out.append((ids[order], s[order, j]))
    return out, s


def test_dequantise_rows_matches_readme_and_lut():
    from earthgrep_index.layerview import dequantise_rows

    v = np.arange(-127, 128, dtype=np.int8)
    readme = (v.astype(np.float64) / 127.5) ** 2 * np.sign(v)
    lut = readme[v.astype(np.int16) + 127]
    np.testing.assert_allclose(dequantise_rows(v[None])[0], readme, rtol=1e-6)
    np.testing.assert_allclose(lut, readme)


def test_exact_scan_matches_bruteforce(tmp_path):
    make_layer(tmp_path / "l40", level_m=40, size=48, masked_frac=0.2, seed=5)
    layer = LayerView(tmp_path / "l40")
    q = unit(np.random.default_rng(9).normal(size=(3, 64))).astype(np.float32)
    res = exact.exact_scan(layer, q, top_n=500, bins=BINS, workers=2, shard_dir=tmp_path / "shards", chunk=1000)
    ref, s = _bruteforce(layer, q, 500)
    for j in range(3):
        np.testing.assert_array_equal(res["ids"][j], ref[j][0])
        np.testing.assert_allclose(res["scores"][j], ref[j][1], atol=1e-5)
    assert res["n_valid"] == s.shape[0]
    np.testing.assert_array_equal(res["hist"].sum(1), [s.shape[0]] * 3)
    # float32 scan vs float64 brute force: a score within float32 rounding of a bin edge may land one bin over
    diff = res["hist"][0] - np.histogram(np.clip(s[:, 0], -1, 1 - 1e-9), BINS)[0]
    assert np.abs(diff).sum() <= 2


def test_exact_scan_resumes_from_shards(tmp_path, monkeypatch):
    make_layer(tmp_path / "l40", level_m=40, size=16, seed=2)
    layer = LayerView(tmp_path / "l40")
    q = unit(np.random.default_rng(1).normal(size=(2, 64))).astype(np.float32)
    first = exact.exact_scan(layer, q, top_n=50, bins=BINS, workers=2, shard_dir=tmp_path / "s", chunk=100)

    def boom(*a, **k):
        raise AssertionError("shard was recomputed")

    monkeypatch.setattr(exact, "_scan_shard", boom)
    again = exact.exact_scan(layer, q, top_n=50, bins=BINS, workers=2, shard_dir=tmp_path / "s", chunk=100)
    np.testing.assert_array_equal(first["ids"], again["ids"])
    assert first["shards_reused"] == 0
    assert again["shards_reused"] == again["shards"] == 2  # 2 tiles -> 2 shards


def test_exact_scan_refuses_shards_from_other_queries(tmp_path):
    make_layer(tmp_path / "l40", level_m=40, size=16, seed=2)
    layer = LayerView(tmp_path / "l40")
    q = unit(np.random.default_rng(1).normal(size=(2, 64))).astype(np.float32)
    exact.exact_scan(layer, q, top_n=50, bins=BINS, workers=1, shard_dir=tmp_path / "s", chunk=100)
    with pytest.raises(ValueError, match="different"):
        exact.exact_scan(layer, q[::-1].copy(), top_n=50, bins=BINS, workers=1, shard_dir=tmp_path / "s", chunk=100)


def test_resume_with_another_tile_partition_is_refused(tmp_path, monkeypatch):
    # the review reproduced n_valid 687 instead of 459 when a 1-shard run was resumed with 2 shards
    make_layer(tmp_path / "l40", level_m=40, size=16, seed=2)
    layer = LayerView(tmp_path / "l40")
    q = unit(np.random.default_rng(1).normal(size=(2, 64))).astype(np.float32)
    monkeypatch.setattr(exact, "SHARDS_PER_WORKER", 1)  # 1 worker -> 1 shard over both tiles
    exact.exact_scan(layer, q, top_n=50, bins=BINS, workers=1, shard_dir=tmp_path / "s", chunk=100)
    monkeypatch.setattr(exact, "SHARDS_PER_WORKER", 4)  # 2 workers -> 2 shards of one tile each
    with pytest.raises(ValueError, match="different"):
        exact.exact_scan(layer, q, top_n=50, bins=BINS, workers=2, shard_dir=tmp_path / "s", chunk=100)


def test_summarise_reports_ties_at_rank_boundaries_and_handles_short_lists(tmp_path):
    make_layer(tmp_path / "l40", level_m=40, size=4, masked_frac=0.0)
    layer = LayerView(tmp_path / "l40")
    ids = internal_ids(0, np.arange(10))
    res = {
        "ids": ids[None],
        "scores": np.array([[9, 8, 8, 7, 6, 5, 4, 3, 2, 1]], np.float32),
        "hist": np.zeros((1, len(exact.BINS) - 1), np.int64),
    }
    row = exact.summarise(layer, ["q"], res)[0]
    assert row["score_at_rank"] == {"1": 9.0}
    assert row["out_of_band_share_in_top"] == {}
    assert row["ties_at_rank"] == {}
