import sys
from pathlib import Path

import pytest

from bench40m import sysmon

STAT = """cpu  100 5 50 800 20 0 25 0 0 0
cpu0 50 2 25 400 10 0 12 0 0 0
"""
NETDEV = """Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls
    lo: 9999 10 0 0 0 0 0 0 9999 10 0 0 0 0 0 0
  ens4: 1000 5 0 0 0 0 0 0 300 4 0 0 0 0 0 0
  ens5: 24 1 0 0 0 0 0 0 0 0 0 0 0 0 0 0
"""


def test_cpu_jiffies_counts_idle_and_iowait_as_not_busy():
    busy, total = sysmon.cpu_jiffies(STAT)
    assert total == 1000
    assert busy == 1000 - 800 - 20


def test_net_rx_bytes_sums_every_interface_but_loopback():
    assert sysmon.net_rx_bytes(NETDEV) == 1024


def test_summary_from_two_samples():
    a = {"t": 0.0, "busy": 100, "total": 1000, "rx": 0}
    b = {"t": 10.0, "busy": 600, "total": 2000, "rx": 5_000_000_000}
    s = sysmon.interval(a, b, ncpu=64)
    assert s == {"t": 10.0, "busy_cores": 32.0, "rx_MB_s": 500.0}


@pytest.mark.skipif(not Path("/proc/stat").exists(), reason="needs Linux /proc")
def test_run_returns_the_command_exit_code(tmp_path):
    out = tmp_path / "m.json"
    rc = sysmon.run([sys.executable, "-c", "raise SystemExit(3)"], out, every=0.1)
    assert rc == 3
    assert out.exists()
