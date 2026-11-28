"""Memory and load of the search box, so a decision on a smaller box rests on numbers (Linus, 28 Nov 2026: would
64 GB of RAM instead of 96 GB slow searches down?). Read by GET /health ("memory") and logged per request.

- host: /proc/meminfo of the box (a container sees the host's): total, available, page cache, the active part of the
  page cache (file pages used more than once lately: the hot working set) and anonymous memory.
- container: the search container's cgroup (all its processes, scan workers included): process memory (anon), page
  cache charged to it, current and peak.
- load: per /v1/ request its time, the disk reads (vmstat pgpgin) and major page faults while it ran (box-wide, so
  overlapping requests share them), and how many requests ran at once. Requests on a box with too little RAM read
  more from disk: more pgpgin and major faults for the same searches, and slower ones.
- fit_64gb: process memory + hot page cache + 8 GB for the OS and Docker, against 64 GB. A rough rule, not a test.
"""

import contextlib
import statistics
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

GB = 1000**3
OS_GB = 8.0  # kernel, Docker, the gate and the agent-free rest of the box (rough)
SMALL_GB = 64.0  # i7ie.2xlarge


def _read_kv(path: Path, scale: int = 1) -> dict[str, int]:
    """`key value [kB]` or `key: value kB` lines -> {key: value * scale}; {} if the file is not there."""
    out: dict[str, int] = {}
    try:
        text = path.read_text()
    except OSError:
        return out
    for line in text.splitlines():
        parts = line.replace(":", " ").split()
        if len(parts) >= 2 and parts[1].isdigit():
            out[parts[0]] = int(parts[1]) * scale
    return out


def host_memory(meminfo: Path = Path("/proc/meminfo")) -> dict[str, float]:
    m = _read_kv(meminfo, 1024)  # kB
    keys = {
        "total_gb": "MemTotal",
        "available_gb": "MemAvailable",
        "cache_gb": "Cached",
        "active_file_gb": "Active(file)",
        "inactive_file_gb": "Inactive(file)",
        "anon_gb": "AnonPages",
    }
    return {k: round(m[v] / GB, 1) for k, v in keys.items() if v in m}


def container_memory(cgroup: Path = Path("/sys/fs/cgroup")) -> dict[str, float]:
    stat = _read_kv(cgroup / "memory.stat")
    out = {k + "_gb": round(stat[k] / GB, 1) for k in ("anon", "file", "active_file") if k in stat}
    for name, key in (("memory.current", "current_gb"), ("memory.peak", "peak_gb")):
        with contextlib.suppress(OSError, ValueError, IndexError):
            out[key] = round(int((cgroup / name).read_text().split()[0]) / GB, 1)
    return out


def vmstat(path: Path = Path("/proc/vmstat")) -> dict[str, int]:
    v = _read_kv(path)
    return {"majfault": v.get("pgmajfault", 0), "read_kb": v.get("pgpgin", 0)}


@dataclass
class _Req:
    t0: float
    vm0: dict[str, int]
    at_once: int
    most: int = field(default=0)


class Load:
    """Requests in flight and a window of finished ones (thread safe; FastAPI runs sync endpoints in a pool)."""

    def __init__(self, window: int = 2000, vm: Any = vmstat) -> None:
        self._vm = vm
        self._lock = threading.Lock()
        self._active: dict[int, _Req] = {}
        self._next = 0
        self.done: deque[tuple[float, str, float, float, int, int]] = deque(maxlen=window)
        self.total = 0
        self.peak = 0
        self.since = time.time()

    def begin(self) -> int:
        vm0 = self._vm()
        with self._lock:
            self._next += 1
            n = len(self._active) + 1
            self.peak = max(self.peak, n)
            for r in self._active.values():
                r.most = max(r.most, n)
            self._active[self._next] = _Req(time.perf_counter(), vm0, n, n)
            return self._next

    def end(self, token: int, path: str) -> dict[str, float]:
        vm1 = self._vm()
        with self._lock:
            r = self._active.pop(token)
            ms = (time.perf_counter() - r.t0) * 1000
            read_mb = max(0, vm1["read_kb"] - r.vm0["read_kb"]) / 1024
            maj = max(0, vm1["majfault"] - r.vm0["majfault"])
            self.done.append((time.time(), path, ms, read_mb, maj, r.most))
            self.total += 1
        return {"ms": round(ms, 1), "disk_read_mb": round(read_mb, 1), "majfaults": maj, "at_once": r.most}

    def summary(self) -> dict[str, Any]:
        with self._lock:
            done, now, peak, total = list(self.done), len(self._active), self.peak, self.total

        def pct(xs: list[float], q: int) -> float:
            if not xs:
                return 0.0
            return (
                round(statistics.quantiles(xs, n=100, method="inclusive")[q - 1], 1) if len(xs) > 1 else round(xs[0], 1)
            )

        out: dict[str, Any] = {"requests": total, "in_flight": now, "peak_at_once": peak, "since": round(self.since)}
        if done:
            ms, mb, maj = [d[2] for d in done], [d[3] for d in done], [d[4] for d in done]
            out |= {
                "window": len(done),
                "overlapping_share": round(sum(d[5] > 1 for d in done) / len(done), 3),
                "ms_p50": pct(ms, 50),
                "ms_p95": pct(ms, 95),
                "disk_read_mb_p50": pct(mb, 50),
                "disk_read_mb_p95": pct(mb, 95),
                "majfaults_p95": pct([float(x) for x in maj], 95),
            }
        return out


def fit_small(host: dict[str, float], container: dict[str, float], small_gb: float = SMALL_GB) -> dict[str, Any]:
    """Process memory + hot page cache + OS share against the small box's RAM (rough)."""
    anon = container.get("anon_gb", host.get("anon_gb"))
    hot = host.get("active_file_gb")
    if anon is None or hot is None:
        return {}
    need = round(anon + hot + OS_GB, 1)
    return {"needed_gb": need, "of_gb": small_gb, "fits": need <= small_gb}
