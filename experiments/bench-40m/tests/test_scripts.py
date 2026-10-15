"""The shell scripts that protect results against a spot preemption, run for real with shims: a fake `gcloud` that
logs its calls, a fake `tmux` that runs the job synchronously, and a fake GCE marker file."""

import os
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _exe(path: Path, body: str) -> Path:
    path.write_text("#!/usr/bin/env bash\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


@pytest.fixture
def env(tmp_path):
    shims = tmp_path / "shims"
    shims.mkdir()
    log = tmp_path / "gcloud.log"
    # gcloud storage rsync ... SRC DST: log the call; `storage ls` lists nothing
    _exe(shims / "gcloud", f'echo "$*" >> {log}\n')
    # tmux: `new-session -d -s NAME bash FILE` runs FILE now; `has-session` finds no session
    _exe(shims / "tmux", 'if [[ $1 == new-session ]]; then shift 4; exec "$@"; fi\nexit 1\n')
    dmi = tmp_path / "product_name"
    dmi.write_text("Google Compute Engine\n")
    data = tmp_path / "data"
    (data / "runs" / "OLD").mkdir(parents=True)
    (data / "runs" / "OLD" / "run.json").write_text("{}")
    e = os.environ | {
        "PATH": f"{shims}:{os.environ['PATH']}",
        "BENCH_DMI_FILE": str(dmi),
        "BENCH_DATA_DIR": str(data),
        "BENCH_BUCKET": "gs://bucket",
        "BENCH_RUNS_PREFIX": "runs-test",
        "BG_DIR": str(tmp_path / "bg"),
    }
    return {"env": e, "data": data, "log": log, "tmp": tmp_path}


def _make_run(data: Path, run_id: str) -> str:
    """A command that writes a run directory the way runinfo does (data, then run.json)."""
    d = f"{data}/runs/{run_id}"
    return f"mkdir -p {d} && echo x > {d}/x.npz && echo {{}} > {d}/run.json"


def test_run_and_backup_syncs_only_the_runs_its_command_wrote(env):
    cmd = _make_run(env["data"], "NEW1") + " && " + _make_run(env["data"], "NEW2")
    r = subprocess.run([SCRIPTS / "run_and_backup.sh", "--", "bash", "-c", cmd], env=env["env"], capture_output=True)
    assert r.returncode == 0, r.stderr
    calls = env["log"].read_text().splitlines()
    synced = [c for c in calls if c.startswith("storage rsync")]
    assert any(c.endswith(f"{env['data']}/runs/NEW1 gs://bucket/runs-test/NEW1") for c in synced)
    assert any(c.endswith(f"{env['data']}/runs/NEW2 gs://bucket/runs-test/NEW2") for c in synced)
    assert not any("/OLD" in c for c in calls)
    # two passes per run, sidecars (json) excluded from the first: never a run.json without its data
    assert sum("/NEW1 " in c for c in synced) == 2
    assert "json" in next(c for c in synced if "/NEW1 " in c)


def test_run_and_backup_keeps_the_command_exit_code_and_still_backs_up(env):
    cmd = _make_run(env["data"], "FAILED") + " && exit 3"
    r = subprocess.run([SCRIPTS / "run_and_backup.sh", "--", "bash", "-c", cmd], env=env["env"], capture_output=True)
    assert r.returncode == 3
    assert "/runs/FAILED gs://bucket/runs-test/FAILED" in env["log"].read_text()


def test_bg_backs_up_the_run_before_the_exit_code_file_exists(env):
    bg = env["env"]["BG_DIR"]
    # gcloud records whether the exit-code file already existed when the backup ran
    _exe(
        Path(env["env"]["PATH"].split(":")[0]) / "gcloud",
        f'echo "$* exit_file=$([[ -e {bg}/job.exit ]] && echo yes || echo no)" >> {env["log"]}\n',
    )
    r = subprocess.run(
        [SCRIPTS / "bg.sh", "job", "--", "bash", "-c", _make_run(env["data"], "BGRUN")],
        env=env["env"],
        capture_output=True,
        cwd=env["tmp"],
    )
    assert r.returncode == 0, r.stderr
    backups = [c for c in env["log"].read_text().splitlines() if "/runs/BGRUN" in c]
    assert backups
    assert all(c.endswith("exit_file=no") for c in backups)
    assert (Path(bg) / "job.exit").read_text().strip() == "0"


def test_backup_with_a_runs_prefix_skips_runs_already_under_runs_in_the_bucket(env):
    shims = Path(env["env"]["PATH"].split(":")[0])
    # `storage ls gs://bucket/runs/` lists the other machine's run OLD
    _exe(shims / "gcloud", f'echo "$*" >> {env["log"]}\n[[ $2 == ls ]] && echo gs://bucket/runs/OLD/\nexit 0\n')
    r = subprocess.run(
        [
            SCRIPTS / "backup.sh",
            "--data-dir",
            env["data"],
            "--bucket",
            "gs://bucket",
            "--levels",
            "",
            "--runs-prefix",
            "runs-test",
        ],
        env=env["env"],
        capture_output=True,
    )
    assert r.returncode == 0, r.stderr
    synced = [c for c in env["log"].read_text().splitlines() if c.startswith("storage rsync")]
    assert len(synced) == 2
    assert all("^(OLD)/" in c and c.endswith(f"{env['data']}/runs gs://bucket/runs-test") for c in synced)


def test_showdown_pipeline_records_every_step_continues_after_a_failure_and_shuts_down_last(env, tmp_path):
    import shutil

    repo = tmp_path / "repo"
    b = repo / "experiments" / "bench-40m"
    (b / "scripts").mkdir(parents=True)
    (b / "vm").mkdir()
    for f in ("run_and_backup.sh", "backup.sh", "showdown_pipeline.sh"):
        shutil.copy(SCRIPTS / f, b / "scripts" / f)
    _exe(b / "vm" / "setup.sh", "echo setup\n")
    _exe(b / "scripts" / "restore.sh", 'echo restore "$@"\n')
    shims = Path(env["env"]["PATH"].split(":")[0])
    events = tmp_path / "events.log"
    _exe(shims / "sudo", f'echo "sudo $*" >> {events}\n')
    _exe(shims / "gcloud", f'echo "gcloud $*" >> {events}\n')
    _exe(shims / "timeout", 'shift 2\nexec "$@"\n')  # --kill-after=60 Nm CMD...
    # uv run python -m MODULE ...: M2 fails; every method run writes a run directory and prints a JSON line
    data = env["data"]
    _exe(
        shims / "uv",
        f"""args="$*"
if [[ $args == *"--method M2"* ]]; then echo boom >&2; exit 1; fi
id=r$RANDOM$RANDOM; mkdir -p {data}/runs/$id; echo {{}} > {data}/runs/$id/run.json
echo "{{\\"run_id\\": \\"$id\\"}}"
""",
    )
    (data / "osmref").mkdir()
    (data / "osmref" / "airport.parquet").write_text("")  # what the restore step's rsync of the OSM reference brings
    e = env["env"] | {
        "REPO": str(repo),
        "DATA": str(data),
        "BUCKET": "gs://bucket",
        "PREFIX": "runs-test",
        "HOME": str(tmp_path),
    }
    r = subprocess.run(["bash", b / "scripts" / "showdown_pipeline.sh"], env=e, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    status = next(data.glob("showdown-*/STATUS.md")).read_text()
    rows = [line for line in status.splitlines() if line.startswith("| ") and not line.startswith("| step")]
    steps = {line.split("|")[1].strip(): line.split("|")[4].strip() for line in rows}
    assert list(steps) == ["setup", "restore", "M0", "M3", "M1", "M2", "M4", "eval", "report"]
    assert steps["M2"].startswith("failed (1")
    assert all(v == "ok" for k, v in steps.items() if k != "M2")
    ev = events.read_text().splitlines()
    assert ev[0] == "sudo shutdown -h +200"
    assert ev[-1] == "sudo shutdown -h now"
    assert sum("STATUS.md" in x for x in ev) == 9  # pushed after every step
    final = max(i for i, x in enumerate(ev) if x.startswith("gcloud storage rsync --recursive") and "/showdown-" in x)
    assert final == len(ev) - 2  # the final sync of everything comes right before the shutdown
    # every method run reached the bucket through run_and_backup.sh
    assert sum("gs://bucket/runs-test/r" in x for x in ev) >= 2 * 6
