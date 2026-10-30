import json
import sys

import numpy as np
import pytest

from earthgrep_search import bench_v2


def run(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, "argv", ["bench_v2", *argv])
    bench_v2.main()
    return [json.loads(x) for x in capsys.readouterr().out.splitlines()]


@pytest.fixture(autouse=True)
def index_env(monkeypatch, synthetic_index):
    monkeypatch.setenv("EARTHGREP_INDEX_DIR", str(synthetic_index))
    monkeypatch.setenv("EARTHGREP_SCAN_N_CELLS", "500")


def test_latency_then_fit(monkeypatch, capsys, tmp_path):
    lines = run(
        monkeypatch, capsys, "latency", "--regions", "US-AA", "US-AA+US-BB", "--cells", "300", "1000", "4000",
        "--users", "1", "2", "--queries", "2", "--workers", "1",
    )  # fmt: skip
    assert {r["scope"] for r in lines} == {"US-AA", "US-AA+US-BB"}
    assert {r["pass"] for r in lines} == {"first", "warm"}
    assert {r["rule"] for r in lines} == {None, "base", "lr"}
    assert len([r for r in lines if r["users"] == 2 and r["cells"] == 300]) == 2 * 2 * 4  # scopes x passes x scans
    assert all(r["cells_scanned"] >= min(r["cells"], r["cells_in_scope"]) for r in lines)
    f = tmp_path / "e1.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in lines) + "\nnot json\n")
    fits = run(monkeypatch, capsys, "fit", str(f), "--target-ms", "500")
    assert {(x["fit"], x["users"]) for x in fits} == {("first", 1), ("first", 2), ("warm", 1), ("warm", 2)}
    assert all(x["n"] is None or x["n"] % 500_000 == 0 for x in fits)


def test_fit_solves_for_the_target():
    lines = [
        {"pass": "warm", "users": 1, "cells": c, "cells_scanned": c, "ms": 50 + c / 20_000} for c in (1e6, 4e6, 16e6)
    ]
    (f,) = bench_v2.fit(lines, 500)
    assert f["fixed_ms"] == pytest.approx(50)
    assert f["cells_per_s"] == pytest.approx(20e6)
    assert f["n"] == 9_000_000


def test_recall_exact_scope_is_perfect(monkeypatch, capsys, tmp_path):
    v = np.random.default_rng(0).normal(size=(2, 64)).astype(np.float32)
    monkeypatch.setenv("EARTHGREP_SCAN_N_CELLS", "5000")
    np.save(tmp_path / "q.npy", v)
    (tmp_path / "q.json").write_text(json.dumps({"vectors": v.tolist()}))
    for path in ("q.npy", "q.json"):
        lines = run(
            monkeypatch, capsys, "recall", "--vectors", str(tmp_path / path), "--regions", "US-AA",
            "--cells", "200", "--k", "10", "50", "--workers", "1",
        )  # fmt: skip
        summ = {(x["rule"], x["cells"]): x for x in lines if x.get("summary")}
        assert summ[("base", 3000)]["recall@50_mean"] == 1.0  # n = 5,000 > 3,000 cells: the base rule scans all
        assert summ[(None, 200)]["recall@50_mean"] < 1.0
        assert len([x for x in lines if not x.get("summary")]) == 2 * 3
