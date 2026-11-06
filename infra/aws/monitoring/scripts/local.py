"""Isolated monitoring fixture runner. Python standard library + Docker Compose only.

Usage: python infra/aws/monitoring/scripts/local.py up|test|down
No production credentials or connections are used. Down preserves local fixture volumes.
"""

import argparse
import base64
import importlib.util
import json
import os
import secrets
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parents[2]
LOCAL = ROOT / ".local"
URL = "http://127.0.0.1:3300"
COMPOSE = ["docker", "compose", "-f", str(ROOT / "compose.local.yml")]


def run(args: list[str], text: str | None = None, env: dict | None = None) -> str:
    result = subprocess.run(args, input=text, text=True, encoding="utf-8", capture_output=True, env=env, check=False)
    if result.returncode:
        # Never print command environment or credentials on failure.
        message = result.stderr[-4000:] or result.stdout[-4000:]
        for path in LOCAL.glob("*password"):
            password = path.read_text().strip()
            if password:
                message = message.replace(password, "[REDACTED]")
        raise RuntimeError(message)
    return result.stdout


def sql(database: str, statement: str, role: str = "postgres") -> str:
    env = os.environ.copy()
    env["MONITOR_DB_PASSWORD"] = (LOCAL / "monitor_db_password").read_text().strip()
    env["MONITOR_COLLECTOR_PASSWORD"] = (LOCAL / "collector_password").read_text().strip()
    return run(
        [
            *COMPOSE,
            "exec",
            "-T",
            "-e",
            "MONITOR_DB_PASSWORD",
            "-e",
            "MONITOR_COLLECTOR_PASSWORD",
            "postgres",
            "psql",
            "-U",
            role,
            "-d",
            database,
            "-v",
            "ON_ERROR_STOP=1",
            "-qAt",
        ],
        statement,
        env,
    )


def prepare() -> None:
    LOCAL.mkdir(exist_ok=True)
    # The folder keeps other local users out. The files must stay readable by the containers' own users (Grafana
    # is uid 472): Linux bind-mounts compose file secrets with host permissions, so 0600 owned by the developer or
    # the CI runner makes Grafana exit with "Permission denied" (Docker Desktop on Windows/macOS hides this).
    LOCAL.chmod(0o700)
    (LOCAL / ".gitignore").write_text("*\n", encoding="utf-8")
    for name in ["pg_admin_password", "grafana_password", "monitor_db_password", "collector_password"]:
        path = LOCAL / name
        if not path.exists():
            path.write_text(secrets.token_urlsafe(30), encoding="utf-8")
        path.chmod(0o644)
    spec = importlib.util.spec_from_file_location("dashboard_build", ROOT / "grafana" / "build.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("Missing dashboard builder")
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    builder.build()
    builder.build(LOCAL / "dashboards", demo=True)


def initialize() -> None:
    for database in ["earthgrep_app", "earthgrep_dev", "earthgrep_monitoring"]:
        exists = sql("postgres", f"SELECT 1 FROM pg_database WHERE datname='{database}';").strip()
        if not exists:
            sql("postgres", f"CREATE DATABASE {database};")
        if database != "earthgrep_monitoring":
            sql(
                database,
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(name text PRIMARY KEY, applied_at timestamptz DEFAULT now());",
            )
            applied = set(sql(database, "SELECT name FROM schema_migrations;").splitlines())
            for migration in sorted((REPO / "src/common/earthgrep/migrations").glob("*.sql")):
                if migration.name not in applied:
                    sql(
                        database,
                        "BEGIN;\n"
                        + migration.read_text(encoding="utf-8")
                        + f"\nINSERT INTO schema_migrations(name) VALUES ('{migration.name}');\nCOMMIT;",
                    )
            sql(database, (ROOT / "sql/01_indexes.sql").read_text(encoding="utf-8"))
            sql(database, (ROOT / "sql/02_app_views.sql").read_text(encoding="utf-8"))
            if sql(database, "SELECT count(*) FROM query_runs WHERE job_id='fixture-legacy';").strip() == "0":
                sql(database, (ROOT / "sql/04_app_fixture.sql").read_text(encoding="utf-8"))
        else:
            sql(database, (ROOT / "sql/03_aws_store.sql").read_text(encoding="utf-8"))
            if sql(database, "SELECT count(*) FROM monitoring.collection_status;").strip() == "0":
                sql(database, (ROOT / "sql/05_aws_fixture.sql").read_text(encoding="utf-8"))
            if sql(database, "SELECT count(*) FROM monitoring.fleet_instances;").strip() == "0":
                sql(database, (ROOT / "sql/06_fleet_fixture.sql").read_text(encoding="utf-8"))


def request(path: str, payload: dict | None = None, authenticated: bool = True) -> tuple[int, dict]:
    headers = {"Content-Type": "application/json"}
    if authenticated:
        password = (LOCAL / "grafana_password").read_text().strip()
        headers["Authorization"] = "Basic " + base64.b64encode(f"nic:{password}".encode()).decode()
    req = urllib.request.Request(
        URL + path, headers=headers, data=json.dumps(payload).encode() if payload is not None else None
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def query(target: dict, datasource: str) -> tuple[int, dict]:
    target = {**target, "datasource": {"type": "grafana-postgresql-datasource", "uid": datasource}}
    now = int(time.time() * 1000)
    return request("/api/ds/query", {"from": str(now - 86400000), "to": str(now), "queries": [target]})


def values(response: dict) -> list:
    return [
        value
        for result in response.get("results", {}).values()
        for frame in result.get("frames", [])
        for column in frame.get("data", {}).get("values", [])
        for value in column
    ]


def smoke() -> None:
    checks = 0
    assert request("/api/search", authenticated=False)[0] in (401, 403), "Anonymous dashboard access allowed"
    checks += 1
    alert_status, rules = request("/api/v1/provisioning/alert-rules")
    assert alert_status == 200
    assert {r["uid"] for r in rules} >= {"eg-app-failures", "eg-app-spend", "eg-source-health"}
    assert all(r["noDataState"] == "NoData" and r["execErrState"] == "Error" for r in rules)
    checks += 1
    status, sources = request("/api/datasources")
    assert status == 200
    assert {"eg-app", "eg-dev", "eg-aws", "eg-cloudwatch"} <= {s["uid"] for s in sources}
    checks += 1
    for path in sorted((LOCAL / "dashboards").glob("*.json")):
        dashboard = json.loads(path.read_text(encoding="utf-8"))
        status, actual = request(f"/api/dashboards/uid/{dashboard['uid']}")
        assert status == 200
        assert "SYNTHETIC" in json.dumps(actual)
        checks += 1
        for panel in dashboard["panels"]:
            for target in panel.get("targets", []):
                if "rawSql" not in target:
                    continue  # No live CloudWatch in the local fixture stack.
                uid = target["datasource"]["uid"]
                for source in ["eg-app", "eg-dev"] if uid == "${environment}" else [uid]:
                    status, response = query(target, source)
                    assert status == 200, (panel["title"], response)
                    assert all(not x.get("error") for x in response["results"].values()), response
                    assert "PRIVATE" not in json.dumps(response), "Private fixture content leaked"
                    checks += 1

    def raw(statement: str, source: str = "eg-app") -> tuple[int, dict]:
        return query({"refId": "A", "rawQuery": True, "rawSql": statement, "format": "table"}, source)

    assert 6 in values(raw("SELECT count(*) FROM monitoring.jobs")[1]), "Job deduplication failed"
    spend = values(raw("SELECT sum(cost_usd)::float8 FROM monitoring.cost_events")[1])
    assert any(isinstance(x, (int, float)) and abs(x - 0.25) < 1e-6 for x in spend), spend
    checks += 2
    for statement in [
        "SELECT * FROM public.users",
        "SELECT text FROM public.messages",
        "DELETE FROM public.query_runs",
        "CREATE TABLE public.monitoring_forbidden(id int)",
    ]:
        status, result = raw(statement)
        assert status >= 400 or any(x.get("error") for x in result.get("results", {}).values()), statement
        checks += 1
    security = json.loads((LOCAL / "dashboards/eg-security.json").read_text(encoding="utf-8"))
    audit = next(p for p in security["panels"] if p["title"].startswith("Management event"))
    assert not values(query(audit["targets"][0], "eg-aws")[1]), "Failed source showed healthy audit values"
    checks += 1
    health = next(p for p in security["panels"] if p["title"].startswith("Collection health"))
    health_sql = health["targets"][0]["rawSql"]
    freshness_rule = next(rule for rule in rules if rule["uid"] == "eg-source-health")
    alert_target = freshness_rule["data"][0]["model"]
    old_audit = sql(
        "earthgrep_monitoring",
        "SELECT to_jsonb(c)::text FROM monitoring.collection_status c WHERE source='cloudtrail';",
    ).strip()
    try:
        fresh_alert_count = None
        for minutes, expected_health in [(35, "ok"), (80, "stale")]:
            sql(
                "earthgrep_monitoring",
                "UPDATE monitoring.collection_status SET status='ok', error_code=NULL, "
                f"succeeded_at=now()-interval '{minutes} minutes' WHERE source='cloudtrail';",
            )
            audit_values = values(query(audit["targets"][0], "eg-aws")[1])
            assert bool(audit_values) == (expected_health == "ok"), (minutes, audit_values)
            checks += 1
            status, response = raw(f"SELECT health FROM ({health_sql}) AS health WHERE source='cloudtrail'", "eg-aws")
            assert status == 200, response
            assert values(response) == [expected_health], response
            checks += 1
            status, response = query(alert_target, "eg-aws")
            assert status == 200
            alert_count = values(response)[0]
            if expected_health == "ok":
                fresh_alert_count = alert_count
            else:
                assert alert_count == fresh_alert_count + 1, "Stale CloudTrail did not increment freshness alert"
            checks += 1
    finally:
        audit_json = old_audit.replace("'", "''")
        sql(
            "earthgrep_monitoring",
            "UPDATE monitoring.collection_status c SET status=r.status,attempted_at=r.attempted_at,"
            "succeeded_at=r.succeeded_at,error_code=r.error_code FROM "
            f"json_populate_record(NULL::monitoring.collection_status,'{audit_json}'::json) r "
            "WHERE c.source=r.source;",
        )
    costs = json.loads((LOCAL / "dashboards/eg-costs.json").read_text(encoding="utf-8"))
    aws_spend = next(p for p in costs["panels"] if p["title"].startswith("AWS month to date"))
    assert any(
        isinstance(value, (int, float)) and abs(value - 12.34) < 1e-6
        for value in values(query(aws_spend["targets"][0], "eg-aws")[1])
    ), "Today's supplied AWS cost bucket is missing"
    checks += 1
    guard = next(p for p in security["panels"] if p["title"].startswith("GuardDuty findings"))
    old = sql(
        "earthgrep_monitoring", "SELECT succeeded_at FROM monitoring.collection_status WHERE source='guardduty';"
    ).strip()
    try:
        sql(
            "earthgrep_monitoring",
            "UPDATE monitoring.collection_status SET succeeded_at=now()-interval '1 day' WHERE source='guardduty';",
        )
        assert not values(query(guard["targets"][0], "eg-aws")[1]), "Stale findings were displayed as current"
        checks += 1
    finally:
        sql(
            "earthgrep_monitoring",
            f"UPDATE monitoring.collection_status SET succeeded_at='{old}'::timestamptz WHERE source='guardduty';",
        )
    fleet = json.loads((LOCAL / "dashboards/eg-fleet.json").read_text(encoding="utf-8"))
    vms = next(p for p in fleet["panels"] if p["title"] == "Every VM in the project")
    status, response = query(vms["targets"][0], "eg-aws")
    assert status == 200, response
    shown = values(response)
    assert {"demo-search", "demo-app-1", "demo-lab"} <= set(shown), "Fleet table is missing a VM"
    assert "/ 40% of 107 GB, /mnt/nvme 91% of 7500 GB" in shown, "Per-drive disk summary is wrong"
    checks += 1
    old_fleet = sql(
        "earthgrep_monitoring", "SELECT succeeded_at FROM monitoring.collection_status WHERE source='fleet';"
    ).strip()
    try:
        sql(
            "earthgrep_monitoring",
            "UPDATE monitoring.collection_status SET succeeded_at=now()-interval '1 hour' WHERE source='fleet';",
        )
        assert not values(query(vms["targets"][0], "eg-aws")[1]), "A stale fleet snapshot was shown as current"
        checks += 1
    finally:
        sql(
            "earthgrep_monitoring",
            f"UPDATE monitoring.collection_status SET succeeded_at='{old_fleet}'::timestamptz WHERE source='fleet';",
        )
    report = {
        "status": "passed",
        "checks": checks,
        "fixture_only": True,
        "live_aws_checked": False,
        "at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    (LOCAL / "test-report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["up", "test", "down"])
    action = parser.parse_args().action
    if action == "down":
        print(run([*COMPOSE, "down"]))  # Deliberately no --volumes; preserve the user's local work.
        return
    if action == "up":
        prepare()
        print(run([*COMPOSE, "up", "-d", "--wait", "postgres"]))
        initialize()
        # Provisioned alert rules are loaded at startup; recreate the process, preserving its volume.
        print(run([*COMPOSE, "up", "-d", "--force-recreate", "grafana"]))
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            try:
                if request("/api/health", authenticated=False)[0] == 200:
                    break
            except (OSError, ValueError):
                pass
            time.sleep(2)
        else:
            raise RuntimeError("Grafana did not become healthy in 90 seconds")
        print(f"Local SYNTHETIC preview: {URL}/d/eg-fleet; username nic; password file {LOCAL / 'grafana_password'}")
    else:
        smoke()


if __name__ == "__main__":
    main()
