"""earthgrep_search.memload: memory readings and the per-request load window behind GET /health "memory"."""

import threading
from pathlib import Path

from earthgrep_search import memload

MEMINFO = """MemTotal:       98000000 kB
MemAvailable:   60000000 kB
Cached:         50000000 kB
AnonPages:      10000000 kB
Active(file):   20000000 kB
Inactive(file): 30000000 kB
"""


def test_host_and_container_memory(tmp_path: Path) -> None:
    (tmp_path / "meminfo").write_text(MEMINFO)
    h = memload.host_memory(tmp_path / "meminfo")
    assert h["total_gb"] == round(98_000_000 * 1024 / 1e9, 1)
    assert h["active_file_gb"] == round(20_000_000 * 1024 / 1e9, 1)
    cg = tmp_path / "cg"
    cg.mkdir()
    (cg / "memory.stat").write_text("anon 12000000000\nfile 40000000000\nactive_file 15000000000\n")
    (cg / "memory.current").write_text("52000000000\n")
    c = memload.container_memory(cg)
    assert c == {"anon_gb": 12.0, "file_gb": 40.0, "active_file_gb": 15.0, "current_gb": 52.0}
    fit = memload.fit_small(h, c)
    assert fit["needed_gb"] == round(12.0 + h["active_file_gb"] + memload.OS_GB, 1)
    assert fit["fits"] is True
    assert memload.host_memory(tmp_path / "missing") == {}
    assert memload.fit_small({}, {}) == {}


def test_load_window_counts_overlap_and_reads() -> None:
    vm = {"majfault": 0, "read_kb": 0}
    load = memload.Load(vm=lambda: dict(vm))
    a = load.begin()
    b = load.begin()  # two at once
    vm["read_kb"] += 2048
    vm["majfault"] += 3
    ra = load.end(a, "/v1/search")
    rb = load.end(b, "/v1/change")
    assert ra["at_once"] == 2
    assert rb["at_once"] == 2
    assert ra["disk_read_mb"] == 2.0
    assert ra["majfaults"] == 3
    c = load.begin()
    load.end(c, "/v1/search")
    s = load.summary()
    assert s["requests"] == 3
    assert s["peak_at_once"] == 2
    assert s["in_flight"] == 0
    assert s["overlapping_share"] == round(2 / 3, 3)
    assert s["window"] == 3


def test_load_is_thread_safe() -> None:
    load = memload.Load(vm=lambda: {"majfault": 0, "read_kb": 0})

    def work() -> None:
        for _ in range(200):
            load.end(load.begin(), "/v1/search")

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert load.total == 1600
    assert load.summary()["in_flight"] == 0
