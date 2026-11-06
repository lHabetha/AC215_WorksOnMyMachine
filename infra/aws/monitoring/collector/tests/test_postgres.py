"""Integration tests need isolated fixture databases, explicitly opted into via environment.

Never point these at production: the AWS store test updates its disposable cost source.
MONITOR_TEST_APP_DSN: reader login to an app DB containing 04_app_fixture.sql.
MONITOR_TEST_AWS_DSN: writer login to a disposable DB initialized with 03_aws_store.sql.
MONITOR_TEST_DISPOSABLE=1 is mandatory.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import psycopg
import pytest

from collector import Store

APP = os.environ.get("MONITOR_TEST_APP_DSN", "")
AWS = os.environ.get("MONITOR_TEST_AWS_DSN", "")
pytestmark = pytest.mark.skipif(
    os.environ.get("MONITOR_TEST_DISPOSABLE") != "1" or not APP or not AWS,
    reason="Explicit disposable PostgreSQL fixtures not configured",
)


def test_actual_views_deduplicate_jobs_and_book_ledger_not_message_cost():
    with psycopg.connect(APP) as conn:
        jobs = conn.execute("SELECT job_id,status,cost_usd,cost_known FROM monitoring.jobs ORDER BY job_id").fetchall()
        assert len(jobs) == 6  # no user message, no duplicate sweeper row
        done = next(row for row in jobs if row[0] == "fixture-done")
        assert done[1:] == ("done", Decimal("0.15"), True)
        unknown = next(row for row in jobs if row[0] == "fixture-legacy-unknown")
        assert unknown[2:] == (None, False)
        assert conn.execute("SELECT sum(cost_usd) FROM monitoring.cost_events").fetchone()[0] == Decimal("0.25")
        assert conn.execute("SELECT count(*) FROM monitoring.cost_events WHERE cost_usd IS NULL").fetchone()[0] == 1
        assert "PRIVATE" not in str(conn.execute("SELECT * FROM monitoring.jobs").fetchall())


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM public.users",
        "SELECT text FROM public.messages",
        "SELECT * FROM public.llm_calls",
        "INSERT INTO public.chats(id,user_id) VALUES(gen_random_uuid(),'bad')",
        "CREATE TABLE public.should_fail(id int)",
        "CREATE TABLE monitoring.should_fail(id int)",
        "DROP VIEW monitoring.jobs",
    ],
)
def test_reader_cannot_read_raw_data_write_or_change_schema(sql):
    with psycopg.connect(APP) as conn:
        with pytest.raises((psycopg.errors.InsufficientPrivilege, psycopg.errors.ReadOnlySqlTransaction)):
            conn.execute(sql)
        conn.rollback()


def test_atomic_claim_only_one_collector_and_failures_preserve_success():
    store = Store(AWS)
    # The source lease is reset only in the explicitly disposable test DB.
    with store.connect() as conn:
        conn.execute("DELETE FROM monitoring.collection_status WHERE source='cost'")
    now = datetime.now(UTC)
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(lambda _: store.claim("cost", now), range(2)))
    assert sorted(claims) == [False, True]
    store.save("cost", [(now.date(), Decimal("1.234567"), True)], now)
    store.failed("cost", now + timedelta(seconds=10), "AccessDeniedException")
    with store.connect() as conn:
        row = conn.execute(
            "SELECT status,succeeded_at,error_code FROM monitoring.collection_status WHERE source='cost'"
        ).fetchone()
        assert row == ("error", now, "AccessDeniedException")
        assert conn.execute("SELECT amount_usd FROM monitoring.aws_cost WHERE date=%s", (now.date(),)).fetchone()[
            0
        ] == Decimal("1.234567")
    assert not store.claim("cost", now + timedelta(hours=23))
    assert store.claim("cost", now + timedelta(hours=25))


def test_fleet_snapshot_replaces_vms_and_buckets_and_prunes_old_samples():
    store = Store(AWS)
    now = datetime.now(UTC)
    first = {
        "instances": [("i-0aaaaaaaaaaaaaaa9", "gone", "t3.large", "running", 2, 8192, now)],
        "samples": [("i-0aaaaaaaaaaaaaaa9", "gone", "cpu_percent", "", 5.0)],
        "buckets": [("old-bucket", "StandardStorage", 1.0, None, now)],
    }
    store.save("fleet", first, now - timedelta(days=20))
    second = {
        "instances": [("i-0bbbbbbbbbbbbbbb1", "eg-data", "r7i.xlarge", "running", 4, 32768, now)],
        "samples": [
            ("i-0bbbbbbbbbbbbbbb1", "eg-data", "mem_used_percent", "", 61.0),
            ("i-0bbbbbbbbbbbbbbb1", "eg-data", "disk_used_percent", "/", 44.0),
        ],
        "buckets": [("new-bucket", "StandardStorage", 2.5e12, None, now)],
    }
    store.save("fleet", second, now)
    with psycopg.connect(AWS) as conn:
        assert conn.execute("SELECT name FROM monitoring.fleet_instances").fetchall() == [("eg-data",)]
        assert conn.execute("SELECT bucket FROM monitoring.bucket_sizes").fetchall() == [("new-bucket",)]
        assert conn.execute("SELECT count(*) FROM monitoring.fleet_samples").fetchone()[0] == 2
        assert conn.execute("SELECT status FROM monitoring.collection_status WHERE source='fleet'").fetchone() == (
            "ok",
        )
