"""Run records: every run gets a run_id (earthgrep.runlog) and a run.json next to its outputs with the parameters,
the git commit of the code, the host, and timings (SPEC: "log parameters, git commit, basis hash and timings")."""

import json
import os
import platform
import subprocess
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from earthgrep.runlog import new_run_id

REPO = Path(__file__).resolve().parents[4]
DMI_PRODUCT = Path("/sys/class/dmi/id/product_name")
GCE_MACHINE_TYPE = "http://metadata.google.internal/computeMetadata/v1/instance/machine-type"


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


def machine() -> str:
    """The GCE machine type (e.g. c4d-highmem-64-lssd) from the metadata server, so timings name the hardware they
    ran on; off GCE (the Mac) the CPU architecture."""
    if DMI_PRODUCT.exists() and "Google Compute Engine" in DMI_PRODUCT.read_text():
        req = urllib.request.Request(GCE_MACHINE_TYPE, headers={"Metadata-Flavor": "Google"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.read().decode().rsplit("/", 1)[-1]
    return platform.machine()


def start(params: dict, out_root: Path, component: str) -> tuple[str, Path]:
    run_id = new_run_id()
    run_dir = Path(out_root) / "runs" / run_id
    run_dir.mkdir(parents=True)
    record = {
        "run_id": run_id,
        "component": component,
        "git_commit": git_commit(),
        "host": platform.node(),
        "machine": machine(),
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


def check_run(data_dir: Path, run_id: str, level: int, basis_hash: str | None = None) -> None:
    """A run fed into another (exact -> simulate -> sweep, train -> assign) must come from the same layer level, and
    from the same PCA basis when given: l20 and l40 share their tile ids, so the tile check alone cannot tell."""
    rec = json.loads((Path(data_dir) / "runs" / run_id / "run.json").read_text())
    got = rec["params"].get("level")
    if got is None:
        raise ValueError(f"run {run_id} records no level")
    if got != level:
        raise ValueError(f"run {run_id} was made on l{got}, not l{level}")
    if basis_hash is not None and rec.get("basis_hash") != basis_hash:
        raise ValueError(f"run {run_id} used basis {rec.get('basis_hash')}, not {basis_hash}")
