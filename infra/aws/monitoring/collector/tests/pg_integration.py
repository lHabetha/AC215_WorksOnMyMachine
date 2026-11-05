"""Run real database tests in fresh scratch DBs on the LOCAL fixture Compose instance.

Start scripts/local.py up first. No external DSN argument is accepted. Scratch DBs
are retained for inspection; each run uses new random names and never overwrites data.
"""

import importlib.util
import os
import subprocess
import sys
import uuid
from pathlib import Path

from psycopg.conninfo import make_conninfo


def main() -> None:
    root = Path(__file__).resolve().parents[2]
    repo = root.parents[2]
    spec = importlib.util.spec_from_file_location("monitoring_local", root / "scripts" / "local.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("Local fixture runner is missing")
    local = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(local)
    suffix = uuid.uuid4().hex[:12]
    app_db, aws_db = f"monitoring_test_app_{suffix}", f"monitoring_test_aws_{suffix}"
    for name in (app_db, aws_db):
        local.sql("postgres", f'CREATE DATABASE "{name}"')
    migrations = repo / "src" / "common" / "earthgrep" / "migrations"
    for path in sorted(migrations.glob("*.sql")):
        local.sql(app_db, path.read_text(encoding="utf-8"))
    for name in ("01_indexes.sql", "02_app_views.sql", "04_app_fixture.sql"):
        local.sql(app_db, (root / "sql" / name).read_text(encoding="utf-8"))
    local.sql(aws_db, (root / "sql" / "03_aws_store.sql").read_text(encoding="utf-8"))
    # A plausible PostGIS object name alone must never bypass the raw-data guard.
    # This is an ordinary table, deliberately NOT owned by the PostGIS extension.
    local.sql(
        app_db,
        "CREATE TABLE public.spatial_ref_sys (private_value text); GRANT SELECT ON public.spatial_ref_sys TO PUBLIC;",
    )
    try:
        local.sql(app_db, (root / "sql" / "02_app_views.sql").read_text(encoding="utf-8"))
    except RuntimeError as exc:
        if "unexpectedly has raw application access" not in str(exc):
            raise
        print("Same-named non-extension table rejected by raw-access guard (passed)")
    else:
        raise AssertionError("A fake PostGIS reference table bypassed the access guard")
    finally:
        local.sql(app_db, "REVOKE SELECT ON public.spatial_ref_sys FROM PUBLIC;")
    env = os.environ.copy()
    env["MONITOR_TEST_DISPOSABLE"] = "1"
    for key, dbname, user, secret in (
        ("MONITOR_TEST_APP_DSN", app_db, "earthgrep_monitor", "monitor_db_password"),
        ("MONITOR_TEST_AWS_DSN", aws_db, "earthgrep_monitor_writer", "collector_password"),
    ):
        env[key] = make_conninfo(
            host="127.0.0.1",
            port=15432,
            dbname=dbname,
            user=user,
            password=(root / ".local" / secret).read_text().strip(),
        )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-c",
            str(root / "collector" / "pyproject.toml"),
            str(root / "collector" / "tests" / "test_postgres.py"),
            "-q",
        ],
        env=env,
        check=False,
    )
    print(f"Scratch databases retained: {app_db}, {aws_db}")
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
