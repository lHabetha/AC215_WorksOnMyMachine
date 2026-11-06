"""Issue temporary monitoring credentials through an encrypted, read-only SSM handoff.

The local admin profile authorizes only the SSM request. On eg-data, the existing
instance role assumes eg-monitoring-read. Only RSA-encrypted chunks enter command
output or this program's local output file. No host files or services are changed.
"""

import argparse
import base64
import json
import subprocess
import time
from pathlib import Path

ACCOUNT = "094028239533"
INSTANCE = "i-020e2d328aaa680f5"
ROLE = f"arn:aws:iam::{ACCOUNT}:role/eg-monitoring-read"


def remote_command(public_pem: bytes) -> str:
    """Build a public-key-only command; plaintext credentials never reach stdout."""
    if not public_pem.startswith(b"-----BEGIN PUBLIC KEY-----") or len(public_pem) > 2048:
        raise ValueError("An RSA4096 public PEM is required")
    encoded = base64.b64encode(public_pem).decode("ascii")
    return (
        "python3 - <<'EG_MONITORING_HANDOFF'\n"
        + f"""
import base64, json, os, subprocess, sys

def aws(*args):
    result = subprocess.run(['aws', *args, '--region', 'us-west-2', '--output', 'json', '--no-cli-pager'],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    if result.returncode:
        raise RuntimeError('Read-only credential request failed; no diagnostics exposed')
    return json.loads(result.stdout)

try:
    identity = aws('sts', 'get-caller-identity')
    if identity.get('Account') != '{ACCOUNT}' or not identity.get('Arn', '').startswith(
            'arn:aws:sts::{ACCOUNT}:assumed-role/eg-data/'):
        raise RuntimeError('Unexpected source identity')
    public_key = base64.b64decode('{encoded}', validate=True)
    credentials = aws('sts', 'assume-role', '--role-arn', '{ROLE}',
                      '--role-session-name', 'earthgrep-local-monitoring',
                      '--duration-seconds', '3600')['Credentials']
    payload = json.dumps(credentials, separators=(',', ':')).encode()
    chunks = []
    for offset in range(0, len(payload), 384):
        read_fd, write_fd = os.pipe()
        os.write(write_fd, public_key)
        os.close(write_fd)
        try:
            result = subprocess.run(
                ['openssl', 'pkeyutl', '-encrypt', '-pubin', '-inkey', '/proc/self/fd/' + str(read_fd),
                 '-pkeyopt', 'rsa_padding_mode:oaep', '-pkeyopt', 'rsa_oaep_md:sha256',
                 '-pkeyopt', 'rsa_mgf1_md:sha256'],
                input=payload[offset:offset+384], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                pass_fds=(read_fd,), timeout=10)
        finally:
            os.close(read_fd)
        if result.returncode or len(result.stdout) != 512:
            raise RuntimeError('RSA4096 encryption failed; no plaintext emitted')
        chunks.append(base64.b64encode(result.stdout).decode())
    print(json.dumps({{'version': 1, 'algorithm': 'RSA-OAEP-SHA256', 'chunks': chunks}}))
except Exception:
    print('Monitoring credential handoff failed; no credentials exposed', file=sys.stderr)
    sys.exit(1)
EG_MONITORING_HANDOFF
"""
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-key", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--aws-cli", default="aws")
    parser.add_argument("--profile", default="earthgrep")
    args = parser.parse_args()

    def aws(*command: str) -> dict:
        result = subprocess.run(
            [
                args.aws_cli,
                *command,
                "--profile",
                args.profile,
                "--region",
                "us-west-2",
                "--output",
                "json",
                "--no-cli-pager",
            ],
            capture_output=True,
            text=True,
            timeout=45,
        )
        if result.returncode:
            raise RuntimeError("AWS request failed; inspect permissions/session without exposing credentials")
        return json.loads(result.stdout)

    identity = aws("sts", "get-caller-identity")
    if identity.get("Account") != ACCOUNT:
        raise RuntimeError("Refusing to send a command outside the Earthgrep account")
    params = {"commands": [remote_command(args.public_key.read_bytes())], "executionTimeout": ["120"]}
    response = aws(
        "ssm",
        "send-command",
        "--document-name",
        "AWS-RunShellScript",
        "--instance-ids",
        INSTANCE,
        "--comment",
        "Read-only monitoring role handoff; encrypted output only",
        "--parameters",
        json.dumps(params),
    )
    command_id = response["Command"]["CommandId"]
    print(f"SSM read-only handoff command: {command_id}", flush=True)
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        time.sleep(3)
        try:
            invocation = aws("ssm", "get-command-invocation", "--command-id", command_id, "--instance-id", INSTANCE)
        except RuntimeError:
            continue
        if invocation["Status"] in {"Pending", "InProgress", "Delayed"}:
            continue
        if invocation["Status"] != "Success":
            raise RuntimeError(f"Read-only handoff {command_id} failed; no credential output printed")
        envelope = json.loads(invocation["StandardOutputContent"].strip())
        if envelope.get("version") != 1 or envelope.get("algorithm") != "RSA-OAEP-SHA256":
            raise RuntimeError("Unexpected encrypted handoff format")
        chunks = envelope.get("chunks", [])
        if not 1 <= len(chunks) <= 20 or any(len(base64.b64decode(c, validate=True)) != 512 for c in chunks):
            raise RuntimeError("Invalid RSA4096 ciphertext chunks")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(envelope, indent=2) + "\n", encoding="utf-8")
        print(f"Encrypted monitoring credentials written to {args.output}")
        return
    raise TimeoutError(f"Read-only handoff {command_id} did not finish within 150 seconds")


if __name__ == "__main__":
    main()
