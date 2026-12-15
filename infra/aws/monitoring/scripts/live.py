"""Local LIVE dashboard over a separately opened SSM PostgreSQL tunnel; no host deployment."""

import argparse
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import tarfile
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local/live"


def run(args: list[str], env: dict | None = None) -> str:
    result = subprocess.run(args, capture_output=True, text=True, check=False, env=env)
    if result.returncode:
        # Commands contain only public settings and protected file paths; never echo file contents.
        raise RuntimeError(
            f"Command failed with exit {result.returncode}; inspect service status without printing secrets"
        )
    return result.stdout


def prepare(secret_dir: Path) -> None:
    LOCAL.mkdir(parents=True, exist_ok=True)
    receipt = json.loads(
        run(
            [
                sys.executable,
                str(ROOT / "scripts/bundle.py"),
                "--available-environments",
                "dev",
                "--instance-id",
                "i-020e2d328aaa680f5",
            ]
        )
    )
    bundle = Path(receipt["path"])
    if hashlib.sha256(bundle.read_bytes()).hexdigest() != receipt["sha256"]:
        raise RuntimeError("Local bundle integrity failure")
    with tarfile.open(bundle) as archive:
        for member in archive.getmembers():
            if "/grafana/provisioning/" in member.name:
                path = ROOT / ".local/live-provisioning" / member.name.split("/grafana/provisioning/", 1)[1]
            elif "/grafana/dashboards/" in member.name:
                path = ROOT / ".local/live-dashboards" / member.name.split("/grafana/dashboards/", 1)[1]
            else:
                continue
            if not member.isfile() or not path.resolve().is_relative_to((ROOT / ".local").resolve()):
                raise RuntimeError("Invalid archive member")
            source = archive.extractfile(member)
            if source is None:
                raise RuntimeError("Missing archive member")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(source.read())
    dashboard_dir = ROOT / ".local/live-dashboards"
    datasource_file = ROOT / ".local/live-provisioning/datasources/sources.yml"
    datasource_file.write_text(
        datasource_file.read_text().replace(
            "authType: default, defaultRegion: us-west-2, assumeRoleArn: $MONITOR_AWS_ROLE_ARN",
            "authType: credentials, profile: default, defaultRegion: us-west-2",
        ),
        encoding="utf-8",
    )
    for path in dashboard_dir.glob("*.json"):
        dashboard = json.loads(path.read_text())
        dashboard["panels"][0]["options"]["content"] = (
            "**LIVE DEV DATA.** App database not initialized. Runs on this laptop through a private connection. "
        )
        if dashboard["uid"] == "eg-operations":
            dashboard["panels"][0]["options"]["content"] += "Jobs include follow-ups; history covers 31 days. "
        elif dashboard["uid"] == "eg-hosts":
            dashboard["panels"][0]["options"]["content"] += "Memory/disk metrics unavailable: no host agent installed. "
            cpu_template = next(panel for panel in dashboard["panels"] if panel["title"] == "CPU utilization")
            status_template = next(
                panel for panel in dashboard["panels"] if panel["title"] == "EC2 status checks failed"
            )
            # Grafana 13's browser path left this provisioned CloudWatch dimension variable literal.
            # Four inspected IDs avoid a misleading empty graph and permit end-to-end browser validation.
            dashboard["templating"]["list"] = []
            dashboard["refresh"] = "5m"
            dashboard["panels"] = [dashboard["panels"][0]]
            for index, (name, instance_id) in enumerate(
                [
                    ("eg-data", "i-020e2d328aaa680f5"),
                    ("eg-search", "i-032e0b70168c94e89"),
                    ("eg-app-1", "i-0aba044b7142d5364"),
                    ("eg-app-2", "i-0d9ca390b34a4708e"),
                ]
            ):
                status_panel = json.loads(json.dumps(status_template))
                status_panel["id"] = index + 2
                status_panel["type"] = "stat"
                status_panel["title"] = f"EC2 status checks failed · {name}"
                status_panel["gridPos"] = {"x": index * 6, "y": 3, "w": 6, "h": 4}
                status_panel["fieldConfig"]["defaults"].update(
                    {
                        "color": {"mode": "thresholds"},
                        "noValue": "Unavailable",
                        "thresholds": {
                            "mode": "absolute",
                            "steps": [{"color": "green", "value": None}, {"color": "red", "value": 1}],
                        },
                    }
                )
                status_panel["options"] = {
                    "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                    "colorMode": "value",
                    "graphMode": "none",
                }
                cpu_panel = json.loads(json.dumps(cpu_template))
                cpu_panel["id"] = index + 6
                cpu_panel["title"] = f"CPU utilization · {name}"
                cpu_panel["gridPos"] = {"x": (index % 2) * 12, "y": 7 + (index // 2) * 8, "w": 12, "h": 8}
                cpu_panel["fieldConfig"]["defaults"].update(
                    {
                        "color": {"mode": "fixed", "fixedColor": "blue"},
                        "custom": {
                            "drawStyle": "line",
                            "lineWidth": 2,
                            "fillOpacity": 10,
                            "axisPlacement": "auto",
                            "scaleDistribution": {"type": "linear"},
                            "showPoints": "never",
                            "spanNulls": False,
                            "hideFrom": {"legend": False, "tooltip": False, "viz": False},
                        },
                    }
                )
                cpu_panel["options"] = {"legend": {"showLegend": False}, "tooltip": {"mode": "single"}}
                for panel in [status_panel, cpu_panel]:
                    panel["targets"][0]["dimensions"]["InstanceId"] = [instance_id]
                    dashboard["panels"].append(panel)
        elif dashboard["uid"] == "eg-costs":
            dashboard["panels"][0]["options"]["content"] += (
                "LLM history: 93 days. AWS cost is a cached estimate. Unknown cost is not free. "
            )
        elif dashboard["uid"] == "eg-security":
            dashboard["panels"][0]["options"]["content"] += (
                "Freshness: GuardDuty 20 min; CloudTrail 70 min; billing 26 h. "
            )
        for panel in dashboard["panels"]:
            if any("error_code" in target.get("rawSql", "") for target in panel.get("targets", [])):
                panel["fieldConfig"]["overrides"].append(
                    {
                        "matcher": {"id": "byName", "options": "error_code"},
                        "properties": [{"id": "noValue", "value": "—"}],
                    }
                )
            if panel["title"] == "Scope and escalation":
                panel["options"]["content"] = (
                    "Management events cover this AWS region; this is not a complete user-access audit. "
                    "Open AWS for investigation. **Email notifications are not configured.**"
                )
        path.write_text(json.dumps(dashboard, indent=2) + "\n", encoding="utf-8")
    if secret_dir.is_symlink() or not secret_dir.is_dir():
        raise RuntimeError("An existing protected credential handoff directory is required")
    db_file = secret_dir / "db-secrets.json"
    credentials_file = secret_dir / "aws-credentials.json"
    if not db_file.is_file() or not credentials_file.is_file():
        raise RuntimeError("Awaiting approved encrypted database/AWS credential handoffs")
    db = json.loads(db_file.read_text())
    credentials = json.loads(credentials_file.read_text())
    credentials = credentials.get("Credentials", credentials)
    expiry = datetime.fromisoformat(credentials["Expiration"].replace("Z", "+00:00"))
    if (expiry - datetime.now(UTC)).total_seconds() < 300:
        raise RuntimeError("Read-role credentials need renewal before startup")
    for path in dashboard_dir.glob("*.json"):
        dashboard = json.loads(path.read_text())
        dashboard["panels"][0]["options"]["content"] += (
            f" **AWS access expires {expiry:%H:%M UTC}.** Use the local Renew access shortcut if needed."
        )
        dashboard["panels"][0]["gridPos"]["h"] = 3
        path.write_text(json.dumps(dashboard, indent=2) + "\n", encoding="utf-8")
    for key in ["AccessKeyId", "SecretAccessKey", "SessionToken"]:
        if not credentials.get(key) or any(c in credentials[key] for c in "\n\r"):
            raise RuntimeError("Invalid temporary read-role credential structure")
    dsn = urlsplit(db["collector_dsn"])
    if dsn.scheme not in {"postgresql", "postgres"} or dsn.path != "/earthgrep_monitoring":
        raise RuntimeError("Collector DSN must target the dedicated monitoring database")
    if dsn.username != "earthgrep_monitor_writer":
        raise RuntimeError("Collector credential is not the restricted writer")
    netloc = dsn.netloc.rsplit("@", 1)[0] + "@host.docker.internal:15433"
    values = {
        "monitor_db_password": db["monitor_db_password"],
        "collector_dsn": urlunsplit((dsn.scheme, netloc, dsn.path, dsn.query, dsn.fragment)),
    }
    for name, value in values.items():
        path = secret_dir / name
        if path.is_symlink():
            raise RuntimeError("Refusing credential symlink")
        path.write_text(value, encoding="utf-8")
        path.chmod(0o600)
    aws_dir = secret_dir / "scoped-aws"
    aws_dir.mkdir(mode=0o700, exist_ok=True)
    aws_temporary = aws_dir / ".credentials.tmp"
    aws_temporary.write_text(
        "[default]\n"
        + f"aws_access_key_id = {credentials['AccessKeyId']}\n"
        + f"aws_secret_access_key = {credentials['SecretAccessKey']}\n"
        + f"aws_session_token = {credentials['SessionToken']}\n",
        encoding="utf-8",
    )
    aws_temporary.chmod(0o600)
    aws_temporary.replace(aws_dir / "credentials")
    grafana_password = secret_dir / "live_grafana_password"
    if not grafana_password.exists():
        grafana_password.write_text(secrets.token_urlsafe(36), encoding="utf-8")
        grafana_password.chmod(0o600)
    (LOCAL / "runtime.env").write_text(f'MONITOR_LIVE_SECRETS_DIR="{secret_dir.as_posix()}"\n', encoding="utf-8")
    (LOCAL / "access-status.json").write_text(
        json.dumps(
            {"mode": "local-live", "environment": "dev", "aws_credentials_expire_at": expiry.isoformat()}, indent=2
        )
        + "\n",
        encoding="utf-8",
    )
    (LOCAL / "launcher.json").write_text(
        json.dumps({"python": sys.executable, "secrets_dir": str(secret_dir)}, indent=2) + "\n", encoding="utf-8"
    )
    print("Local live configuration prepared; credentials remain inside the protected handoff folder.")


def renew(folder: Path) -> None:
    aws_cli = shutil.which("aws") or str(Path.home() / "AppData/Local/Programs/Amazon/AWSCLIV2/aws.exe")
    powershell = shutil.which("pwsh")
    if not powershell:
        raise RuntimeError("PowerShell 7 is required for the Windows DPAPI credential handoff")
    run(
        [
            sys.executable,
            str(ROOT / "scripts/issue_readonly_credentials.py"),
            "--public-key",
            str(folder / "public.pem"),
            "--output",
            str(folder / "aws-credentials.encrypted.json"),
            "--aws-cli",
            aws_cli,
        ]
    )
    run(
        [
            powershell,
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(folder / "decrypt.ps1"),
            "-CiphertextFile",
            str(folder / "aws-credentials.encrypted.json"),
            "-Destination",
            str(folder / "aws-credentials.json"),
        ]
    )
    prepare(folder)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "up", "start", "test", "down", "renew", "watch"])
    parser.add_argument("--secrets-dir", type=Path, required=True)
    args = parser.parse_args()
    folder = args.secrets_dir.resolve()
    compose = ["docker", "compose", "--env-file", str(LOCAL / "runtime.env"), "-f", str(ROOT / "compose.live.yml")]
    if args.action == "watch":
        # Renewal is a local process: no server installation, no admin credentials mounted into containers.
        lock_file = (LOCAL / "watch.lock").open("a+b")
        lock_file.write(b"0")
        lock_file.flush()
        lock_file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("The local credential renewal helper is already running.")
            return
        (LOCAL / "renewal-status.json").write_text(
            json.dumps({"status": "watching", "pid": os.getpid(), "at_utc": datetime.now(UTC).isoformat()}, indent=2)
            + "\n",
            encoding="utf-8",
        )
        while True:
            if "grafana" not in run([*compose, "ps", "--services", "--filter", "status=running"]).splitlines():
                return  # A deliberate stop must never restart itself during the next credential renewal.
            status = json.loads((LOCAL / "access-status.json").read_text())
            expiry = datetime.fromisoformat(status["aws_credentials_expire_at"])
            if (expiry - datetime.now(UTC)).total_seconds() < 900:
                try:
                    renew(folder)
                    run([*compose, "up", "-d", "--force-recreate", "--no-build", "--wait", "--wait-timeout", "180"])
                    state = {"status": "renewed", "at_utc": datetime.now(UTC).isoformat()}
                except RuntimeError:
                    state = {
                        "status": "renewal_required",
                        "at_utc": datetime.now(UTC).isoformat(),
                        "action": "Sign in to the Earthgrep AWS profile, then use the local renewal launcher.",
                    }
                    for path in (ROOT / ".local/live-dashboards").glob("*.json"):
                        dashboard = json.loads(path.read_text())
                        content = dashboard["panels"][0]["options"]["content"]
                        marker = "**ACCESS RENEWAL REQUIRED.** Sign in to AWS and run the local renewal launcher. "
                        if marker not in content:
                            dashboard["panels"][0]["options"]["content"] = marker + content
                            path.write_text(json.dumps(dashboard, indent=2) + "\n", encoding="utf-8")
                    (LOCAL / "renewal-status.json").write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
                    return
                (LOCAL / "renewal-status.json").write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
            time.sleep(60)
    if args.action == "down":
        print(run([*compose, "down"]))
        return
    if args.action in {"prepare", "up"}:
        prepare(folder)
    if args.action == "start":
        credential_file = folder / "aws-credentials.json"
        credential_data = json.loads(credential_file.read_text()) if credential_file.exists() else {}
        credential_data = credential_data.get("Credentials", credential_data)
        expiry = datetime.fromisoformat(
            credential_data.get("Expiration", "1970-01-01T00:00:00+00:00").replace("Z", "+00:00")
        )
        if (expiry - datetime.now(UTC)).total_seconds() < 900:
            renew(folder)
        else:
            prepare(folder)
    if args.action == "renew":
        renew(folder)
        print(run([*compose, "up", "-d", "--force-recreate", "--no-build", "--wait", "--wait-timeout", "180"]))
        print("Read-role credentials renewed and only local monitoring containers refreshed.")
    if args.action in {"up", "start"}:
        run([*compose, "config", "--quiet"])
        run([*compose, "build", "collector"])
        print(run([*compose, "up", "-d", "--force-recreate", "--wait", "--wait-timeout", "180"]))
        print("LOCAL LIVE dashboard: http://localhost:3301/d/eg-operations (username nic)")
    elif args.action == "test":
        print(
            run(
                [
                    sys.executable,
                    str(ROOT / "scripts/live_verify.py"),
                    "--url",
                    "http://127.0.0.1:3301",
                    "--password-file",
                    str(folder / "live_grafana_password"),
                    "--available-environments",
                    "dev",
                    "--instance-id",
                    "i-020e2d328aaa680f5",
                    "--report",
                    str(LOCAL / "test-report.json"),
                    "--dashboards-dir",
                    str(ROOT / ".local/live-dashboards"),
                    "--require-literal-hosts",
                ],
                os.environ.copy(),
            )
        )


if __name__ == "__main__":
    main()
