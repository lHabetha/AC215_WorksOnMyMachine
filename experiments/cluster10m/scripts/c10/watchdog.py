"""Watchdog of the study + atlas runs: polls the bucket's atlas/control/ every POLL_S seconds.

    python -m c10.watchdog          (tmux session "watchdog", started by ~/c10/hook.sh at boot)

Control objects (an object, or a Cloud Console "folder" = the placeholder object NAME/):
- STOP      graceful, within ~10 min: flag ~/c10/STOP (the atlas runner stops between units), wait up to GRACE_S for
            the runner, then end it (the current unit is abandoned; finished units are kept), regenerate the study
            and atlas reports from everything completed, upload, pause the Cloud Scheduler job, shut down.
- STOP_NOW  immediate, within ~2 min: upload logs and PROGRESS.md, pause the job, shut down.
- STOP_TEST harmless: logs one line and writes atlas/control/STOP_TEST.ack; ignored afterwards.
- STALL GUARD (no fixed deadline since 17 Oct): when no atlas unit has finished for STALL_S (atlas/manifest.jsonl
  updated) AND no supervisor heartbeat for STALL_S (atlas/control/HEARTBEAT updated), graceful stop.
- a deadline in ~/c10/DEADLINE is honoured only if non-zero (it is "0 none" now).
Every stop writes ~/c10/stopped, which keeps the @reboot hook from starting anything again.
"""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
C10 = HOME / "c10"
V1 = "gs://earthgrep-dev-layers/cluster10m-" + (C10 / "bucket-ts").read_text().strip()
CONTROL = f"{V1}/atlas/control"
JOB = "earthgrep-c4d-autostart"
POLL_S = 120
GRACE_S = 360
DEADLINE_MARGIN_S = 20 * 60
STALL_S = 3 * 3600
LOG = C10 / "watchdog.log"
PY = str(HOME / "repo/experiments/bench-40m/.venv/bin/python")
RUNNERS = ("c10.studydriver", "c10.atlasdriver")


def log(msg: str, **kw: object) -> None:
    line = json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "msg": msg, **kw})
    with LOG.open("a") as fh:
        fh.write(line + "\n")
    print(line, flush=True)


def gcloud(*args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["gcloud", *args], capture_output=True, text=True, timeout=timeout)


def control_names() -> set[str]:
    try:
        r = gcloud("storage", "ls", f"{CONTROL}/")
    except subprocess.TimeoutExpired:
        log("control listing timed out")
        return set()
    return {line.rstrip("/").rsplit("/", 1)[-1] for line in r.stdout.split() if line.startswith("gs://")}


def updated(rel: str) -> float | None:
    """Last update time (epoch) of an object under the run prefix, None if absent."""
    try:
        r = gcloud("storage", "ls", "-l", f"{V1}/{rel}")
    except subprocess.TimeoutExpired:
        return None
    for line in r.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2].startswith("gs://"):
            return time.mktime(time.strptime(parts[1], "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
    return None


def runner_pids() -> list[int]:
    out = subprocess.run(["pgrep", "-f", f"{PY} -m ({'|'.join(RUNNERS)})"], capture_output=True, text=True).stdout
    return [int(p) for p in out.split() if int(p) != os.getpid()]


def env(kind: str) -> dict:
    data = {"study": "/mnt/data/study", "atlas": "/mnt/data/atlas"}[kind]
    return os.environ | {"C10_V1_BUCKET": V1, "C10_BUCKET": f"{V1}/{kind}", "C10_DATA": data,
                         "C10_CACHE": "/mnt/data/cache", "PYTHONPATH": f"{C10}:{HOME}/repo/src/ingest"}


def upload_logs() -> None:
    for f in ("study.log", "watchdog.log", "atlas.log", "hook.log", "handover.log"):
        p = C10 / f
        if p.exists():
            try:
                gcloud("storage", "cp", str(p), f"{V1}/atlas/control/logs/{f}", timeout=60)
            except subprocess.TimeoutExpired:
                log("log upload timed out", file=f)


def pause_and_shutdown(reason: str) -> None:
    for _ in range(5):
        try:
            if gcloud("scheduler", "jobs", "pause", JOB, "--location", "us-central1", "--project", "earthgrep-dev").returncode == 0:
                log("scheduler job paused")
                break
        except subprocess.TimeoutExpired:
            pass
        time.sleep(10)
    log("shutdown", reason=reason)
    subprocess.run(["sudo", "shutdown", "-h", "now"])
    sys.exit(0)


def immediate(reason: str) -> None:
    (C10 / "stopped").write_text(f"{reason} {time.strftime('%FT%TZ', time.gmtime())}\n")
    log("immediate stop", reason=reason)
    for kind in ("atlas", "study"):
        p = Path(env(kind)["C10_DATA"]) / ("PROGRESS.md" if kind == "atlas" else "REPORT.md")
        if p.exists():
            gcloud("storage", "cp", str(p), f"{V1}/{kind}/PROGRESS.md", timeout=60)
    upload_logs()
    pause_and_shutdown(reason)


def graceful(reason: str) -> None:
    (C10 / "stopped").write_text(f"{reason} {time.strftime('%FT%TZ', time.gmtime())}\n")
    (C10 / "STOP").write_text(reason + "\n")
    log("graceful stop", reason=reason)
    t0 = time.time()
    while runner_pids() and time.time() - t0 < GRACE_S:
        time.sleep(10)
    for pid in runner_pids():  # abandon the current step / unit: its process group goes with it
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        except ProcessLookupError:
            pass
    time.sleep(15)
    for kind, module in (("study", "c10.studyreport"), ("atlas", "c10.atlasreport")):
        if Path(env(kind)["C10_DATA"]).exists():
            try:
                subprocess.run([PY, "-m", module], env=env(kind), timeout=240)
                log("report regenerated", kind=kind)
            except subprocess.TimeoutExpired:
                log("report timed out", kind=kind)
    upload_logs()
    pause_and_shutdown(reason)


def main() -> None:
    deadline = int((C10 / "DEADLINE").read_text().split()[0])  # 0 = no deadline
    started = time.time()
    state_f = C10 / "watchdog-state.json"
    state = json.loads(state_f.read_text()) if state_f.exists() else {}
    log("watchdog start", deadline=time.strftime("%FT%TZ", time.gmtime(deadline)) if deadline else None, poll_s=POLL_S,
        stall_s=STALL_S)
    n = 0
    while True:
        names = control_names()
        if "STOP_NOW" in names:
            immediate("STOP_NOW")
        if "STOP" in names:
            graceful("STOP")
        if deadline and time.time() >= deadline - DEADLINE_MARGIN_S:
            graceful("deadline")
        if n % 5 == 0 and time.time() - started > STALL_S:
            last_unit = updated("atlas/manifest.jsonl") or started
            last_beat = updated("atlas/control/HEARTBEAT") or started
            if time.time() - max(last_unit, started) > STALL_S and time.time() - max(last_beat, started) > STALL_S:
                graceful("stall guard: no unit and no supervisor heartbeat for 3 h")
        if "STOP_TEST" in names and not state.get("stop_test_seen"):
            log("STOP_TEST seen: test only, no action")
            ack = C10 / "STOP_TEST.ack"
            ack.write_text(time.strftime("%FT%TZ", time.gmtime()) + " watchdog saw STOP_TEST\n")
            gcloud("storage", "cp", str(ack), f"{CONTROL}/STOP_TEST.ack")
            state["stop_test_seen"] = True
            state_f.write_text(json.dumps(state))
        n += 1
        if n % 15 == 0:
            log("heartbeat", runners=len(runner_pids()))
            upload_logs()
        time.sleep(POLL_S)


if __name__ == "__main__":
    main()
