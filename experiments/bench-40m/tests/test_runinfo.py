import json

from bench40m import runinfo


def test_runinfo_writes_commit_params_and_timings(tmp_path, monkeypatch):
    (tmp_path / "GIT_COMMIT").write_text("abc123-dirty\n")
    monkeypatch.setenv("BENCH_GIT_COMMIT_FILE", str(tmp_path / "GIT_COMMIT"))
    run_id, run_dir = runinfo.start({"k": 16}, tmp_path / "data", "unit")
    assert run_dir == tmp_path / "data" / "runs" / run_id
    runinfo.finish(run_dir, {"wall_s": 1.5}, basis_hash="ff00")
    rec = json.loads((run_dir / "run.json").read_text())
    assert rec["run_id"] == run_id
    assert rec["git_commit"] == "abc123-dirty"
    assert rec["params"] == {"k": 16}
    assert rec["component"] == "unit"
    assert rec["timings"] == {"wall_s": 1.5}
    assert rec["basis_hash"] == "ff00"
