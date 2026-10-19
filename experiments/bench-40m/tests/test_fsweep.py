import numpy as np
import pytest

from bench40m.firstpass import valid_index_cached
from bench40m.fsweep import candidate_recall
from earthgrep.testing import make_layer
from earthgrep_index.layerview import LayerView


def test_candidate_recall_per_k_and_c():
    exact = np.arange(20_000)
    ids = np.concatenate([np.arange(50), np.arange(100_000, 200_000)])  # the first 50 exact cells, then misses
    r = candidate_recall(ids, exact)
    assert r["100"]["100"] == 0.5
    assert r["100"]["1000"] == 0.5
    assert r["1000"]["1000"] == 0.05
    assert "100000" in r["10000"]


def test_valid_index_cache_roundtrip_and_layer_check(tmp_path):
    make_layer(tmp_path / "a", level_m=40, size=16, masked_frac=0.3, seed=1)
    make_layer(tmp_path / "b", level_m=40, size=16, masked_frac=0.6, seed=2)
    path = tmp_path / "vi.npz"
    first = valid_index_cached(LayerView(tmp_path / "a"), path)
    again = valid_index_cached(LayerView(tmp_path / "a"), path)
    np.testing.assert_array_equal(first["masks"], again["masks"])
    assert again["width"] == 16
    with pytest.raises(ValueError, match="another layer"):
        valid_index_cached(LayerView(tmp_path / "b"), path)


def test_assignment_must_come_from_the_given_training_run(tmp_path):
    from bench40m.fsweep import check_assignment

    (tmp_path / "assign-meta.json").write_text('{"train_run": "A", "k": 64, "n_valid": 10}')
    check_assignment(tmp_path, "A", 64, 10)
    with pytest.raises(ValueError, match="train"):
        check_assignment(tmp_path, "B", 64, 10)
    with pytest.raises(ValueError, match="n_valid"):
        check_assignment(tmp_path, "A", 64, 11)


def test_valid_index_cache_is_per_level(tmp_path):
    from bench40m.firstpass import valid_index_path

    assert valid_index_path(tmp_path, 20) == tmp_path / "work" / "valid-index-l20.npz"
    assert valid_index_path(tmp_path, 40) != valid_index_path(tmp_path, 20)


def test_valid_index_cache_of_a_limited_layer_is_separate(tmp_path):
    from bench40m.firstpass import valid_index_path

    assert valid_index_path(tmp_path, 20, subset="limit3") == tmp_path / "work" / "valid-index-l20-limit3.npz"


def test_assignment_of_another_level_is_refused(tmp_path):
    from bench40m.fsweep import check_assignment

    (tmp_path / "assign-meta.json").write_text('{"train_run": "A", "k": 64, "level_m": 40, "n_valid": 10}')
    check_assignment(tmp_path, "A", 64, 10, level=40)
    with pytest.raises(ValueError, match="l40"):
        check_assignment(tmp_path, "A", 64, 10, level=20)
