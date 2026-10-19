"""Run a command and sample the machine's CPU load and network receive rate while it runs (Linux /proc).

    python -m bench40m.sysmon --out FILE.json [--every 5] -- COMMAND [ARGS...]

Writes FILE.json with the command, its exit code, wall time, received bytes, mean and p90 busy cores and the samples,
and exits with the command's exit code. Used to tune the ingest (tiles/min against network MB/s and CPU load).
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np


def cpu_jiffies(stat: str) -> tuple[int, int]:
    """(busy, total) jiffies over all CPUs from /proc/stat; idle and iowait count as not busy."""
    f = [int(x) for x in stat.splitlines()[0].split()[1:]]
    total = sum(f[:8])  # user nice system idle iowait irq softirq steal (guest is already inside user)
    return total - f[3] - f[4], total


def net_rx_bytes(netdev: str) -> int:
    """Bytes received by every interface except loopback, from /proc/net/dev."""
    rx = 0
    for line in netdev.splitlines()[2:]:
        name, data = line.split(":", 1)
        if name.strip() != "lo":
            rx += int(data.split()[0])
    return rx


def sample() -> dict:
    busy, total = cpu_jiffies(Path("/proc/stat").read_text())
    return {"t": time.time(), "busy": busy, "total": total, "rx": net_rx_bytes(Path("/proc/net/dev").read_text())}


def interval(a: dict, b: dict, ncpu: int) -> dict:
    return {
        "t": round(b["t"] - a["t"], 2),
        "busy_cores": round((b["busy"] - a["busy"]) / (b["total"] - a["total"]) * ncpu, 2),
        "rx_MB_s": round((b["rx"] - a["rx"]) / (b["t"] - a["t"]) / 1e6, 1),
    }


def run(cmd: list[str], out: Path, every: float) -> int:
    ncpu = os.cpu_count() or 1
    first = prev = sample()
    rows = []
    proc = subprocess.Popen(cmd)
    while proc.poll() is None:
        time.sleep(every)
        cur = sample()
        rows.append(interval(prev, cur, ncpu) | {"since_start_s": round(cur["t"] - first["t"], 1)})
        prev = cur
    last = sample()
    busy = np.array([r["busy_cores"] for r in rows]) if rows else np.zeros(1)
    res = {
        "cmd": cmd,
        "exit_code": proc.returncode,
        "cpus": ncpu,
        "wall_s": round(last["t"] - first["t"], 1),
        "net_rx_bytes": last["rx"] - first["rx"],
        "net_rx_MB_s": round((last["rx"] - first["rx"]) / (last["t"] - first["t"]) / 1e6, 1),
        "busy_cores_mean": round((last["busy"] - first["busy"]) / (last["total"] - first["total"]) * ncpu, 2),
        "busy_cores_p90": round(float(np.percentile(busy, 90)), 2),
        "samples": rows,
    }
    out.write_text(json.dumps(res, indent=1))
    return proc.returncode


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--every", type=float, default=5.0)
    p.add_argument("cmd", nargs=argparse.REMAINDER, help="-- COMMAND [ARGS...]")
    args = p.parse_args()
    cmd = args.cmd[1:] if args.cmd[:1] == ["--"] else args.cmd
    if not cmd:
        p.error("no command given")
    sys.exit(run(cmd, args.out, args.every))


if __name__ == "__main__":
    main()
