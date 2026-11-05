"""Exercise remote handoff success/failure without AWS or host mutations."""

import contextlib
import importlib.util
import io
import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

HELPER = Path(__file__).resolve().parents[1] / "monitoring/scripts/issue_readonly_credentials.py"
spec = importlib.util.spec_from_file_location("credential_handoff", HELPER)
assert spec
assert spec.loader
handoff = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handoff)


class CredentialHandoffTests(unittest.TestCase):
    def execute(self, wrong_identity: bool = False, encryption_failure: bool = False) -> tuple[str, str, list]:
        credentials = {"AccessKeyId": "TEST_ACCESS", "SecretAccessKey": "TEST_SECRET", "SessionToken": "T" * 1400}
        calls = []

        def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess:
            calls.append(command)
            if command[:3] == ["aws", "sts", "get-caller-identity"]:
                identity = {
                    "Account": "wrong" if wrong_identity else handoff.ACCOUNT,
                    "Arn": f"arn:aws:sts::{handoff.ACCOUNT}:assumed-role/eg-data/test",
                }
                return subprocess.CompletedProcess(command, 0, json.dumps(identity).encode(), b"")
            if command[:3] == ["aws", "sts", "assume-role"]:
                assert command[command.index("--role-arn") + 1] == handoff.ROLE
                assert command[command.index("--duration-seconds") + 1] == "3600"
                return subprocess.CompletedProcess(command, 0, json.dumps({"Credentials": credentials}).encode(), b"")
            assert command[0] == "openssl"
            assert "rsa_padding_mode:oaep" in command
            assert "rsa_oaep_md:sha256" in command
            assert "rsa_mgf1_md:sha256" in command
            assert 0 < len(kwargs["input"]) <= 384
            assert kwargs["pass_fds"]
            return subprocess.CompletedProcess(command, int(encryption_failure), b"C" * 512, b"private diagnostics")

        command = handoff.remote_command(b"-----BEGIN PUBLIC KEY-----\ntest\n-----END PUBLIC KEY-----\n")
        source = command.split("\n", 1)[1].rsplit("EG_MONITORING_HANDOFF", 1)[0]
        stdout, stderr = io.StringIO(), io.StringIO()
        exit_code = 0
        with (
            patch("subprocess.run", side_effect=run),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            try:
                exec(compile(source, "remote-handoff", "exec"), {})
            except SystemExit as exc:
                exit_code = exc.code
        assert exit_code == (1 if wrong_identity or encryption_failure else 0)
        assert "TEST_ACCESS" not in stdout.getvalue() + stderr.getvalue()
        assert "TEST_SECRET" not in stdout.getvalue() + stderr.getvalue()
        return stdout.getvalue(), stderr.getvalue(), calls

    def test_only_complete_encrypted_chunks_are_emitted(self) -> None:
        stdout, stderr, calls = self.execute()
        envelope = json.loads(stdout)
        assert envelope["version"] == 1
        assert envelope["algorithm"] == "RSA-OAEP-SHA256"
        assert len(envelope["chunks"]) > 1
        assert stderr == ""
        assert len([call for call in calls if call[0] == "aws"]) == 2

    def test_wrong_source_identity_never_issues_credentials(self) -> None:
        stdout, stderr, calls = self.execute(wrong_identity=True)
        assert stdout == ""
        assert "failed" in stderr
        assert len(calls) == 1

    def test_encryption_failure_never_prints_partial_payload_or_diagnostics(self) -> None:
        stdout, stderr, _ = self.execute(encryption_failure=True)
        assert stdout == ""
        assert "private diagnostics" not in stderr


if __name__ == "__main__":
    unittest.main()
