import numpy as np

from bench40m import showdown
from earthgrep.aef import quantise
from earthgrep.testing import unit
from earthgrep_index.layerview import SCALE, dequantise_rows


def test_cluster_subset_top_k_is_exact_on_the_selected_clusters():
    rng = np.random.default_rng(0)
    rows = quantise(unit(rng.normal(size=(6000, 64))))
    q = unit(rng.normal(size=64)).astype(np.float32)
    order = rng.permutation(6000).astype(np.int64)
    offsets = np.array([0, 1000, 2500, 6000])
    cents = unit(rng.normal(size=(3, 64))).astype(np.float32)
    ranks, scores = showdown.cluster_subset_top(rows, order, offsets, cents, q, (q * SCALE).astype(np.float32), 2, 50)
    best = np.argsort(-(cents @ q))[:2]
    cand = np.concatenate([order[offsets[c] : offsets[c + 1]] for c in best])
    exact = dequantise_rows(rows[cand]) @ q
    want = cand[np.argsort(-exact, kind="stable")[:50]]
    assert set(ranks.tolist()) == set(want.tolist())
    np.testing.assert_allclose(scores, np.sort(exact)[::-1][:50], atol=1e-5)
    assert np.all(np.diff(scores) <= 0)


def test_timed_runs_once_untimed_then_reps_and_keeps_the_last_result():
    calls = []

    def fn():
        calls.append(1)
        return len(calls)

    out, secs = showdown.timed(fn, reps=3)
    assert len(calls) == 4
    assert out == 4
    assert len(secs) == 3


def test_seeds_inside_a_smaller_layer_keep_queries_with_any_seed_inside():
    seeds = {
        "seeds": [{"seed_id": "a"}, {"seed_id": "b"}, {"seed_id": "c"}],
        "queries": [{"query_id": "q1", "seed_ids": ["a", "b"]}, {"query_id": "q2", "seed_ids": ["c"]}],
    }
    out = showdown.restrict_seeds(seeds, inside={"a"})
    assert [q["query_id"] for q in out["queries"]] == ["q1"]
    assert out["queries"][0]["seed_ids"] == ["a"]
    assert [s["seed_id"] for s in out["seeds"]] == ["a"]


def test_a_run_saved_midway_is_loadable_and_marked_incomplete(tmp_path):
    run = showdown.Run(tmp_path, {"method": "M4"})
    run.info["build_s"] = 1.5
    run.add("q1", "n16-y10", 100, 1000, np.arange(100), np.linspace(1, 0, 100), [0.1] * 3, [0.2] * 3)
    run.save()
    got = showdown.load_method(tmp_path)
    assert got["meta"]["complete"] is False
    assert got["meta"]["build_s"] == 1.5
    assert list(got["lists"]) == ["q1|n16-y10|100"]
    run.add("q2", "n16-y10", 100, 1000, np.arange(100), np.linspace(1, 0, 100), [0.1] * 3, [0.2] * 3)
    run.save(complete=True)
    got = showdown.load_method(tmp_path)
    assert got["meta"]["complete"] is True
    assert len(got["lists"]) == 2
    assert [p.name for p in tmp_path.iterdir() if "tmp" in p.name] == []
