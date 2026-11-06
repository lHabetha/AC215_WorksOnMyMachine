"""Run the actual shell health producer against deterministic Docker fixtures."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "monitoring/host-health.sh"
BASH = "C:/Program Files/Git/bin/bash.exe" if os.name == "nt" else shutil.which("bash")


@unittest.skipUnless(BASH, "bash is required to exercise the host health producer")
class HostHealthTests(unittest.TestCase):
    def sample(self, output: str, exit_code: int = 0) -> tuple[int, dict]:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            fake = directory / "docker-fixture.sh"
            fake.write_text(f"#!/usr/bin/env bash\nprintf '%s' '{output}'\nexit {exit_code}\n", newline="\n")
            fake.chmod(0o700)
            log = directory / "health.jsonl"
            env = {
                **os.environ,
                "EG_MONITORING_DOCKER_BIN": fake.as_posix(),
                "EG_MONITORING_HEALTH_LOG": log.as_posix(),
            }
            result = subprocess.run([str(BASH), SCRIPT.as_posix()], env=env, capture_output=True, text=True, timeout=10)
            assert log.exists(), result.stderr
            lines = log.read_text().splitlines()
            assert len(lines) == 1
            return result.returncode, json.loads(lines[0])

    def test_counts_and_degraded_health_without_raw_details(self) -> None:
        code, event = self.sample(
            "running|Up 3 minutes (healthy)\nrunning|Up 1 minute (unhealthy)\nexited|Exited (0)\n"
        )
        assert code == 0
        assert event["collection_status"] == "ok"
        assert event["status"] == "degraded"
        assert event["containers_total"] == 3
        assert event["containers_running"] == 2
        assert event["containers_unhealthy"] == 1
        assert event["run_id"].startswith("host-health-")
        assert "Up 3 minutes" not in json.dumps(event)

    def test_empty_daemon_has_no_running_services(self) -> None:
        code, empty = self.sample("")
        assert code == 0
        assert empty["collection_status"] == "ok"
        assert empty["status"] == "no_running"
        assert empty["containers_total"] == 0
        assert empty["containers_running"] == 0

    def test_all_exited_has_no_running_services(self) -> None:
        code, event = self.sample("exited|Exited (0) 2 minutes ago\nexited|Exited (1) 1 minute ago\n")
        assert code == 0
        assert event["collection_status"] == "ok"
        assert event["status"] == "no_running"
        assert event["containers_total"] == 2
        assert event["containers_running"] == 0

    def test_running_containers_cannot_prove_expected_services_healthy(self) -> None:
        code, event = self.sample("running|Up 3 minutes (healthy)\nrunning|Up 1 minute\n")
        assert code == 0
        assert event["collection_status"] == "ok"
        assert event["status"] == "unknown"
        assert event["containers_running"] == 2
        assert event["containers_unhealthy"] == 0

    def test_docker_failure_has_unknown_health_and_null_counts(self) -> None:
        code, failure = self.sample("internal diagnostic must not leak", 1)
        assert code == 1
        assert failure["collection_status"] == "error"
        assert failure["status"] == "unknown"
        assert failure["containers_running"] is None
        assert "internal diagnostic" not in json.dumps(failure)


if __name__ == "__main__":
    unittest.main()
