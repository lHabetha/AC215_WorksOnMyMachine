"""Run records: every run gets a run_id (earthgrep.runlog) and a run.json next to its outputs with the parameters,
the git commit of the code, the host, and timings (SPEC: "log parameters, git commit, basis hash and timings")."""

import json
import os
import platform
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from earthgrep.runlog import new_run_id

REPO = Path(__file__).resolve().parents[4]


def git_commit() -> str:
    """On the VM there is no .git: scripts/sync_to_vm.sh writes the commit to GIT_COMMIT in the repo root."""
    path = Path(os.environ.get("BENCH_GIT_COMMIT_FILE", REPO / "GIT_COMMIT"))
    if path.exists():
        return path.read_text().strip()
    head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], check=True, capture_output=True, text=True)
    dirty = subprocess.run(
        ["git", "-C", str(REPO), "status", "--porcelain"], check=True, capture_output=True, text=True
    )
    return head.stdout.strip() + ("-dirty" if dirty.stdout.strip() else "")


def start(params: dict, out_root: Path, component: str) -> tuple[str, Path]:
    run_id = new_run_id()
    run_dir = Path(out_root) / "runs" / run_id
    run_dir.mkdir(parents=True)
    record = {
        "run_id": run_id,
        "component": component,
        "git_commit": git_commit(),
        "host": platform.node(),
        "started": datetime.now(UTC).isoformat(timespec="seconds"),
        "params": params,
    }
    (run_dir / "run.json").write_text(json.dumps(record, indent=1))
    return run_id, run_dir


def finish(run_dir: Path, timings: dict, **extra: object) -> None:
    path = Path(run_dir) / "run.json"
    record = json.loads(path.read_text())
    record |= {"finished": datetime.now(UTC).isoformat(timespec="seconds"), "timings": timings, **extra}
    path.write_text(json.dumps(record, indent=1))
