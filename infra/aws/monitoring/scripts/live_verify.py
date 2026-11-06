"""Read-only production Grafana checks. Never prints credentials or source data rows."""

from __future__ import annotations

import argparse
import base64
import json
import math
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _pairs(fields: list, columns: list) -> list:
    """zip(..., strict=True) without needing Python 3.10: the data box runs Amazon Linux's python3 (3.9)."""
    if len(fields) != len(columns):
        raise ValueError(f"Grafana frame has {len(fields)} fields but {len(columns)} value columns")
    return list(zip(fields, columns))  # noqa: B905 (strict= is Python 3.10+)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:3300")
    parser.add_argument("--user", default="nic")
    parser.add_argument("--password-file", type=Path, required=True)
    parser.add_argument("--instance-id")
    parser.add_argument("--available-environments", choices=["app", "dev"], nargs="+", default=["app", "dev"])
    parser.add_argument("--report", type=Path)
    parser.add_argument("--dashboards-dir", type=Path, default=ROOT / "grafana/dashboards")
    parser.add_argument("--require-literal-hosts", action="store_true")
    args = parser.parse_args()
    # 10.40.1.11 is the data box's VPC address (infra/aws/common.py DATA_IP), used for ops.earthgrep.com.
    if args.url not in {"http://127.0.0.1:3300", "http://127.0.0.1:3301", "http://10.40.1.11:3300"}:
        raise RuntimeError("Only the host loopback, the data box VPC address or private local tunnel is supported")
    password = args.password_file.read_text().strip()
    authorization = "Basic " + base64.b64encode(f"{args.user}:{password}".encode()).decode()
    checks = 0
    problems = []
    cloudwatch_datapoints = {}

    def request(path: str, payload: dict | None = None, authenticated: bool = True) -> tuple[int, dict]:
        headers = {"Content-Type": "application/json"}
        if authenticated:
            headers["Authorization"] = authorization
        req = urllib.request.Request(
            args.url + path,
            headers=headers,
            data=json.dumps(payload).encode() if payload is not None else None,
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def query(target: dict, uid: str) -> tuple[int, dict]:
        now = int(time.time() * 1000)
        target = {**target, "datasource": {**target.get("datasource", {}), "uid": uid}}
        return request("/api/ds/query", {"from": str(now - 86400000), "to": str(now), "queries": [target]})

    def check(condition: bool, description: str) -> None:
        nonlocal checks
        checks += 1
        if not condition:
            problems.append(description)

    status, health = request("/api/health", authenticated=False)
    check(status == 200 and health.get("database") == "ok", "Grafana database health")
    check(request("/api/search", authenticated=False)[0] in (401, 403), "Anonymous dashboards must be blocked")
    status, sources = request("/api/datasources")
    check(status == 200, "Authenticated datasource access")
    if status != 200:
        raise RuntimeError("Grafana authentication failed; credential value was not logged")
    expected_sources = {"eg-aws", "eg-cloudwatch", *(f"eg-{name}" for name in args.available_environments)}
    check(expected_sources == {s["uid"] for s in sources}, "Only initialized environment datasources")
    status, rules = request("/api/v1/provisioning/alert-rules")
    check(status == 200 and len(rules) == 2 * len(args.available_environments) + 1, "Expected provisioned alert rules")
    if status == 200:
        check(
            all(r["noDataState"] == "NoData" and r["execErrState"] == "Error" for r in rules), "Honest alert failures"
        )
    for source_path in sorted(args.dashboards_dir.glob("*.json")):
        expected = json.loads(source_path.read_text())
        status, actual = request(f"/api/dashboards/uid/{expected['uid']}")
        check(status == 200 and "SYNTHETIC" not in json.dumps(actual), f"Production dashboard {expected['uid']}")
        for panel in expected["panels"]:
            for target in panel.get("targets", []):
                if "rawSql" not in target:
                    if not args.instance_id:
                        continue
                    if args.require_literal_hosts:
                        check(
                            "$" not in json.dumps(target.get("dimensions", {})),
                            f"Browser-ready literal host: {panel['title']}",
                        )
                    else:
                        target = json.loads(json.dumps(target).replace("$instance_id", args.instance_id))
                uid = target["datasource"]["uid"]
                for datasource in (
                    [f"eg-{name}" for name in args.available_environments] if uid == "${environment}" else [uid]
                ):
                    status, result = query(target, datasource)
                    errors = [str(r.get("error"))[:250] for r in result.get("results", {}).values() if r.get("error")]
                    check(
                        status == 200 and all(not r.get("error") for r in result.get("results", {}).values()),
                        f"Panel query {expected['uid']} / {panel['title']} / {datasource}"
                        + (": " + "; ".join(errors).replace(password, "[REDACTED]") if errors else ""),
                    )
                    if datasource == "eg-cloudwatch" and status == 200 and not errors:
                        sample_values = [
                            value
                            for item in result.get("results", {}).values()
                            for frame in item.get("frames", [])
                            for field, column in _pairs(frame["schema"]["fields"], frame["data"]["values"])
                            if field["type"] == "number"
                            for value in column
                            if isinstance(value, (int, float)) and math.isfinite(value)
                        ]
                        samples = len(sample_values)
                        cloudwatch_datapoints[panel["title"]] = {
                            "samples": samples,
                            "min": min(sample_values) if sample_values else None,
                            "max": max(sample_values) if sample_values else None,
                        }
                        if panel["title"].startswith(("CPU utilization", "EC2 status checks failed")):
                            check(samples > 0, f"Actual CloudWatch samples for {panel['title']}")
    for source in [f"eg-{name}" for name in args.available_environments]:
        status, result = query(
            {"refId": "A", "rawSql": "SELECT 1 FROM public.users LIMIT 0", "format": "table", "rawQuery": True},
            source,
        )
        check(
            status >= 400 or any(r.get("error") for r in result.get("results", {}).values()),
            f"Private table restriction {source}",
        )
    report = {
        "status": "failed" if problems else "passed",
        "checks": checks,
        "problems": problems,
        "cloudwatch_queries_checked": bool(args.instance_id),
        "cloudwatch_datapoints": cloudwatch_datapoints,
        "fixture_only": False,
        "at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    if args.report:
        args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))
    raise SystemExit(1 if problems else 0)


if __name__ == "__main__":
    main()
