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


def _run(tmp_path, monkeypatch, level, **finish):
    monkeypatch.setenv("BENCH_GIT_COMMIT_FILE", str(tmp_path / "GIT_COMMIT"))
    (tmp_path / "GIT_COMMIT").write_text("abc\n")
    run_id, run_dir = runinfo.start({"level": level}, tmp_path, "unit")
    runinfo.finish(run_dir, {}, **finish)
    return run_id


def test_check_run_accepts_the_same_level_and_rejects_another(tmp_path, monkeypatch):
    import pytest

    run_id = _run(tmp_path, monkeypatch, 40)
    runinfo.check_run(tmp_path, run_id, level=40)
    with pytest.raises(ValueError, match="l40, not l20"):
        runinfo.check_run(tmp_path, run_id, level=20)


def test_check_run_rejects_a_run_that_records_no_level(tmp_path, monkeypatch):
    import pytest

    run_id = _run(tmp_path, monkeypatch, None)
    with pytest.raises(ValueError, match="records no level"):
        runinfo.check_run(tmp_path, run_id, level=40)


def test_check_run_compares_the_basis_hash(tmp_path, monkeypatch):
    import pytest

    run_id = _run(tmp_path, monkeypatch, 20, basis_hash="aa")
    runinfo.check_run(tmp_path, run_id, level=20, basis_hash="aa")
    with pytest.raises(ValueError, match="basis"):
        runinfo.check_run(tmp_path, run_id, level=20, basis_hash="bb")


def test_run_json_records_the_machine(tmp_path, monkeypatch):
    monkeypatch.setattr(runinfo, "machine", lambda: "c4d-highmem-64-lssd")
    run_id = _run(tmp_path, monkeypatch, 20)
    rec = json.loads((tmp_path / "runs" / run_id / "run.json").read_text())
    assert rec["machine"] == "c4d-highmem-64-lssd"


def test_machine_off_gce_is_the_cpu_architecture(monkeypatch, tmp_path):
    import platform

    monkeypatch.setattr(runinfo, "DMI_PRODUCT", tmp_path / "missing")
    assert runinfo.machine() == platform.machine()
