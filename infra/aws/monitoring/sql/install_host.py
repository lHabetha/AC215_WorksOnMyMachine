"""Explicit host administrator installer; never part of application startup.

Run as root on eg-data with --apply --database earthgrep_dev after readiness review.
Only the chosen existing application's monitoring schema/indexes and the separate
monitoring database are changed. Application rows, migrations, grants and services
are untouched. Secrets remain host-local and are never printed.
"""

from __future__ import annotations

import argparse
import os
import secrets
import subprocess
from pathlib import Path

SECRET_DIR = Path("/opt/earthgrep/monitoring-secrets")
SQL_DIR = Path(__file__).resolve().parent


def run(command: list[str], *, data: str | None = None, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(command, input=data, text=True, capture_output=True, env=env, check=False)
    if result.returncode:
        # Do not echo commands, environment or stderr: they could contain credentials.
        raise RuntimeError("Monitoring installation command failed; inspect privileged server logs")
    return result.stdout.strip()


def admin(database: str, sql: str) -> str:
    return run(
        ["docker", "exec", "-i", "pg", "psql", "-X", "-U", "postgres", "-d", database, "-v", "ON_ERROR_STOP=1", "-At"],
        data=sql,
    )


def secret_file(name: str, uid: int) -> str:
    path = SECRET_DIR / name
    if not path.exists():
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        with os.fdopen(descriptor, "w") as handle:
            handle.write(secrets.token_urlsafe(48) + "\n")
    os.chown(path, uid, uid)
    os.chmod(path, 0o400)
    return path.read_text().strip()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", required=True)
    parser.add_argument("--database", choices=["earthgrep_app", "earthgrep_dev"], required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise SystemExit("Run explicitly as the host administrator")
    database = args.database
    required = admin(
        database,
        "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' "
        "AND table_name IN ('messages','chats','llm_calls','query_runs');",
    )
    if required != "4":
        raise SystemExit("Required application tables are absent; no migration or placeholder is permitted")
    if (
        admin(
            database,
            "SELECT count(*) FROM information_schema.columns WHERE table_schema='public' "
            "AND ((table_name='query_runs' AND column_name='user_id') OR "
            "(table_name='llm_calls' AND column_name='usd'));",
        )
        != "2"
    ):
        raise SystemExit("Required schema version is absent; stop for review")

    SECRET_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(SECRET_DIR, 0o700)
    password = secret_file("monitor_db_password", 472)
    writer_password = secret_file("collector_password", 0)
    environment = dict(os.environ, MONITOR_DB_PASSWORD=password, MONITOR_COLLECTOR_PASSWORD=writer_password)
    for name in ["01_indexes.sql", "02_app_views.sql"]:
        run(
            [
                "docker",
                "exec",
                "-i",
                "-e",
                "MONITOR_DB_PASSWORD",
                "pg",
                "psql",
                "-X",
                "-U",
                "postgres",
                "-d",
                database,
                "-v",
                "ON_ERROR_STOP=1",
            ],
            data=(SQL_DIR / name).read_text(),
            env=environment,
        )
        print(f"{database}: {name} installed")

    exists = admin("postgres", "SELECT count(*) FROM pg_database WHERE datname='earthgrep_monitoring';")
    if exists == "0":
        run(["docker", "exec", "pg", "createdb", "-U", "postgres", "earthgrep_monitoring"])
    run(
        [
            "docker",
            "exec",
            "-i",
            "-e",
            "MONITOR_DB_PASSWORD",
            "-e",
            "MONITOR_COLLECTOR_PASSWORD",
            "pg",
            "psql",
            "-X",
            "-U",
            "postgres",
            "-d",
            "earthgrep_monitoring",
            "-v",
            "ON_ERROR_STOP=1",
        ],
        data=(SQL_DIR / "03_aws_store.sql").read_text(),
        env=environment,
    )
    print("earthgrep_monitoring: isolated AWS cache tables installed")

    dsn_path = SECRET_DIR / "collector_dsn"
    if not dsn_path.exists():
        descriptor = os.open(dsn_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        with os.fdopen(descriptor, "w") as handle:
            handle.write(
                "postgresql://earthgrep_monitor_writer:"
                + writer_password
                + "@127.0.0.1:5432/earthgrep_monitoring?sslmode=disable\n"
            )
    os.chown(dsn_path, 65532, 65532)
    os.chmod(dsn_path, 0o400)

    reader_environment = dict(os.environ, PGPASSWORD=password)
    reader = [
        "docker",
        "exec",
        "-i",
        "-e",
        "PGPASSWORD",
        "pg",
        "psql",
        "-X",
        "-h",
        "127.0.0.1",
        "-U",
        "earthgrep_monitor",
        "-d",
        database,
        "-v",
        "ON_ERROR_STOP=1",
        "-P",
        "pager=off",
    ]
    print(
        run(
            reader,
            data="SHOW statement_timeout; SHOW default_transaction_read_only; "
            "SELECT status,harness,count(*) FROM monitoring.jobs GROUP BY status,harness; "
            "SELECT count(*) AS cost_events,count(*) FILTER(WHERE cost_usd IS NULL) AS unknown_costs "
            "FROM monitoring.cost_events; "
            "EXPLAIN (ANALYZE,BUFFERS,TIMING OFF) SELECT count(*) FROM monitoring.jobs;",
            env=reader_environment,
        )
    )
    denied = subprocess.run(
        reader,
        input="SELECT 1 FROM public.messages LIMIT 0;",
        text=True,
        capture_output=True,
        env=reader_environment,
        check=False,
    )
    if denied.returncode == 0 or "permission denied" not in denied.stderr:
        raise RuntimeError("Reader raw table access denial was not confirmed")
    print("Reader raw-table access denied (verified)")
    print(
        admin(
            database,
            "SELECT r.rolname, bool_or(has_any_column_privilege(r.rolname,c.oid,'SELECT,INSERT,UPDATE') "
            "OR has_table_privilege(r.rolname,c.oid,'DELETE,TRUNCATE')) AS raw_access "
            "FROM pg_roles r CROSS JOIN pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE r.rolname IN ('earthgrep_monitor','earthgrep_monitor_writer') "
            "AND n.nspname='public' AND c.relname IN ('messages','chats','llm_calls','query_runs','users') "
            "AND c.relkind IN ('r','p','v','m','f') GROUP BY r.rolname;",
        )
    )
    print("Monitoring secrets prepared at protected host path; values were not printed")


if __name__ == "__main__":
    main()
