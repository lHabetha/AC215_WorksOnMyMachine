"""Build a checksum-verified production source bundle from an explicit allowlist."""

import argparse
import hashlib
import io
import json
import re
import subprocess
import tarfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parents[2]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--available-environments", choices=["app", "dev"], nargs="+", required=True)
    parser.add_argument("--instance-id", required=True)
    args = parser.parse_args()
    environments = list(dict.fromkeys(args.available_environments))
    if not re.fullmatch(r"i-[0-9a-f]{8,17}", args.instance_id):
        raise RuntimeError("An inspected EC2 instance ID is required")
    relative_files = [
        "compose.production.yml",
        "grafana/entrypoint.sh",
        "UI-README.md",
        "data-README.md",
        "scripts/live_verify.py",
        "scripts/production_setup.py",
        "scripts/deploy_host.sh",
        "sql/01_indexes.sql",
        "sql/02_app_views.sql",
        "sql/03_aws_store.sql",
        "sql/install_host.py",
        "collector/collector.py",
        "collector/pyproject.toml",
        "collector/uv.lock",
        "collector/Dockerfile",
        "collector/Dockerfile.dockerignore",
    ]
    relative_files += [
        str(p.relative_to(ROOT)).replace("\\", "/") for p in (ROOT / "grafana/dashboards").glob("*.json")
    ]
    relative_files += [
        str(p.relative_to(ROOT)).replace("\\", "/") for p in (ROOT / "grafana/provisioning").rglob("*.yml")
    ]
    files = [ROOT / name for name in sorted(relative_files)]
    for path in files:
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(ROOT):
            raise RuntimeError(f"Invalid production input: {path.name}")
        if any(part in {".local", ".venv", "__pycache__", "tests"} for part in path.parts):
            raise RuntimeError("Excluded content in production allowlist")
    payloads = {p.relative_to(REPO).as_posix(): p.read_bytes() for p in files}
    for name, payload in list(payloads.items()):
        if "/grafana/dashboards/" in name:
            dashboard = json.loads(payload)
            unavailable = sorted({"app", "dev"} - set(environments))
            banner = f" **LIVE {', '.join(environments).upper()} DATA.**"
            if unavailable:
                banner += f" {', '.join(unavailable)} database not initialized; excluded until its owner enables it."
            dashboard["panels"][0]["options"]["content"] = (
                dashboard["panels"][0]["options"]["content"].replace(
                    "App/dev are separate sources.", "Each initialized environment has its own source."
                )
                + banner
            )
            for variable in dashboard["templating"]["list"]:
                if variable["name"] == "environment":
                    variable["regex"] = "/^Earthgrep (" + "|".join(environments) + ")$/"
                    variable["current"] = {"text": f"Earthgrep {environments[0]}", "value": f"eg-{environments[0]}"}
                elif variable["name"] == "instance_id":
                    variable["query"] = args.instance_id
                    variable["current"] = {"text": args.instance_id, "value": args.instance_id}
            payloads[name] = (json.dumps(dashboard, indent=2) + "\n").encode()
        elif name.endswith("provisioning/datasources/sources.yml"):
            header, *blocks = payload.decode().split("\n  - name:")
            kept = []
            for block in blocks:
                match = re.search(r"\n    uid: eg-(app|dev)\n", block)
                if match and match[1] not in environments:
                    continue
                if match:
                    block = re.sub(r"\n    isDefault: true", "", block)
                    if match[1] == environments[0]:
                        block = block.replace("\n    editable:", "\n    isDefault: true\n    editable:")
                kept.append(block)
            payloads[name] = (header + "".join("\n  - name:" + block for block in kept)).encode()
        elif name.endswith("provisioning/alerting/rules.yml"):
            alerts = json.loads(payload)
            for group in alerts["groups"]:
                rendered = []
                for rule in group["rules"]:
                    if not rule["uid"].startswith("eg-app-"):
                        rendered.append(rule)
                        continue
                    for environment in environments:
                        copy = json.loads(json.dumps(rule).replace("eg-app", f"eg-{environment}"))
                        copy["title"] = copy["title"].replace("App ", f"{environment.title()} ")
                        copy["annotations"]["summary"] = copy["title"]
                        copy["labels"]["environment"] = environment
                        rendered.append(copy)
                group["rules"] = rendered
            payloads[name] = (json.dumps(alerts, indent=2) + "\n").encode()
    now = datetime.now(UTC)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip()
    manifest = {
        "created_at": now.isoformat(),
        "source_head": revision,
        "contains_uncommitted_monitoring_work": bool(
            subprocess.check_output(["git", "status", "--porcelain", "--", "infra/aws/monitoring"], cwd=REPO)
        ),
        "available_environments": environments,
        "default_instance_id": args.instance_id,
        "files": {name: hashlib.sha256(payload).hexdigest() for name, payload in payloads.items()},
    }
    destination = ROOT / ".local/releases"
    destination.mkdir(parents=True, exist_ok=True)
    bundle = destination / f"earthgrep-monitoring-{now:%Y%m%dT%H%M%SZ}-{revision[:8]}.tar.gz"
    with tarfile.open(bundle, "w:gz") as archive:
        for name, payload in payloads.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(payload)
            entry.mode = 0o644
            archive.addfile(entry, io.BytesIO(payload))
        content = (json.dumps(manifest, indent=2) + "\n").encode()
        entry = tarfile.TarInfo("monitoring-release.json")
        entry.size = len(content)
        entry.mode = 0o644
        archive.addfile(entry, io.BytesIO(content))
    digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
    with tarfile.open(bundle, "r:gz") as archive:
        if set(archive.getnames()) != {*payloads, "monitoring-release.json"}:
            raise RuntimeError("Unexpected production archive member")
        for name, expected_digest in manifest["files"].items():
            member = archive.extractfile(name)
            if member is None or hashlib.sha256(member.read()).hexdigest() != expected_digest:
                raise RuntimeError(f"Archive checksum mismatch: {name}")
    receipt = {"path": str(bundle), "sha256": digest, "bytes": bundle.stat().st_size, "files": len(files)}
    bundle.with_suffix(".receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(receipt))


if __name__ == "__main__":
    main()
