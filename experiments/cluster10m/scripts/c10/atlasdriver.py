"""Atlas driver: runs the units of c10.atlasplan in order, resumable from atlas/manifest.jsonl.

    python -m c10.atlasdriver

Between units it re-reads the plan, checks ~/c10/STOP (graceful stop requested by the watchdog), and writes
PROGRESS.md (phase, units done/total, ETA, CPU use, VM hours, cost). With nothing pending and the plan not FINAL it
waits for new units (checked every 5 min) without a time limit: the watchdog's stall guard ends an abandoned run.
"""

import importlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from c10.common import DATA, fetch, log, upload

STOP = Path.home() / "c10" / "STOP"
MANIFEST = DATA / "manifest.jsonl"


def key(u: dict) -> str:
    """A unit's identity: id plus its version (bumping "v" in the plan re-runs a fixed unit)."""
    return u["id"] + (f"@{u['v']}" if "v" in u else "")


def records() -> list[dict]:
    if not MANIFEST.exists():
        fetch("manifest.jsonl", MANIFEST)
    if not MANIFEST.exists():
        return []
    return [json.loads(line) for line in MANIFEST.read_text().splitlines() if line.strip()]


def done_ids() -> set[str]:
    return {r.get("key", r["id"]) for r in records() if r.get("rc") == 0}


def failures() -> dict[str, int]:
    out: dict[str, int] = {}
    for r in records():
        if r.get("rc") != 0:
            out[r.get("key", r["id"])] = out.get(r.get("key", r["id"]), 0) + 1
    return out


def cpu_busy(sample_s: float = 2.0) -> float:
    def read() -> tuple[int, int]:
        f = [int(x) for x in Path("/proc/stat").read_text().split("\n")[0].split()[1:]]
        return sum(f), f[3] + f[4]

    a = read()
    time.sleep(sample_s)
    b = read()
    return round(1 - (b[1] - a[1]) / max(1, b[0] - a[0]), 3)


def progress(plan, units: list[dict], done: set[str], running: str | None, note: str = "") -> None:
    from c10.atlasreport import progress_md

    (DATA / "PROGRESS.md").write_text(progress_md(plan, units, done, running, cpu_busy(), note))
    upload(DATA / "PROGRESS.md", "PROGRESS.md")


MAX_PAR = 4


def main() -> None:
    """Units run as subprocesses, up to MAX_PAR at once; a unit with "exclusive": True runs alone (timing-sensitive
    search passes and benchmarks). Graceful stop (~/c10/STOP): no new units; running ones finish or are ended by the
    watchdog."""
    DATA.mkdir(parents=True, exist_ok=True)
    import c10.atlasplan as plan

    running: dict[str, tuple] = {}
    last_note = None
    while True:
        plan = importlib.reload(plan)
        units = plan.units()
        by_id = {x["id"]: x for x in units}
        for uid, (proc, u, t0, fh, logf) in list(running.items()):
            rc = proc.poll()
            if rc is None and time.time() - t0 > u["minutes"] * 60:
                proc.kill()
                rc = 124
            if rc is None:
                continue
            fh.close()
            rec = {"id": u["id"], "key": key(u), "phase": u["phase"], "rc": rc, "s": round(time.time() - t0, 1),
                   "end": time.strftime("%FT%TZ", time.gmtime())}
            upload(logf, f"logs/{logf.name}")
            with MANIFEST.open("a") as mf:  # failures are recorded too: a unit is tried at most twice per version
                mf.write(json.dumps(rec) + "\n")
            upload(MANIFEST, "manifest.jsonl")
            if rc != 0:
                log("unit failed", **rec)
            if u.get("report_after"):
                subprocess.run([sys.executable, "-m", "c10.atlasreport"], check=False)
            del running[uid]
            last_note = None
        done = done_ids()
        for x in units:  # finished unit whose local products are gone (restart): restore them from the bucket
            if key(x) in done and x.get("fetch") and not all(Path(p).exists() for p in x.get("local", [])):
                for rel, path in x["fetch"].items():
                    fetch(rel, Path(path))
        ok = {x["id"] for x in units if key(x) in done and all(Path(p).exists() for p in x.get("local", []))}
        fails = failures()
        pending = [x for x in units if x["id"] not in ok and x["id"] not in running and fails.get(key(x), 0) < 2
                   and all(d in ok for d in x.get("deps", []) if d in by_id)]
        if STOP.exists():
            if not running:
                progress(plan, units, ok, None, "graceful stop requested")
                log("stop flag: driver ends")
                return
            time.sleep(10)
            continue
        exclusive_running = any(r[1].get("exclusive") for r in running.values())
        started = False
        for u in pending:
            if exclusive_running or len(running) >= MAX_PAR:
                break
            if u.get("exclusive") and running:
                continue
            logf = DATA / "logs" / f"{u['id']}.log"
            logf.parent.mkdir(parents=True, exist_ok=True)
            fh = logf.open("a")
            proc = subprocess.Popen([sys.executable, "-m", *u["cmd"]], stdout=fh, stderr=subprocess.STDOUT,
                                    env=os.environ | u.get("env", {}))
            running[u["id"]] = (proc, u, time.time(), fh, logf)
            started = True
            exclusive_running = bool(u.get("exclusive"))
        if started or last_note is None:
            note = "" if running else ("all units done" if plan.FINAL and not pending else "waiting for new units")
            progress(plan, units, ok, ", ".join(running) or None, note)
            last_note = note
        if not running and not pending:
            if plan.FINAL:
                return
            time.sleep(300)
            last_note = None
            continue
        time.sleep(10)


if __name__ == "__main__":
    main()
