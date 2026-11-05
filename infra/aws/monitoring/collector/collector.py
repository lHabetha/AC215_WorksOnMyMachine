"""Bounded, read-only AWS collection into a separate monitoring database.

Never runs in an agent/API request. No prompts, CloudTrail raw events, IPs, emails,
resource names, or exception messages are persisted. The PostgreSQL writer cannot
read production app tables. Credentials are obtained by assuming the monitoring role.
"""

import argparse
import json
import logging
import os
import re
import time
import uuid
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3
import psycopg
from botocore.config import Config
from botocore.exceptions import ClientError

LOG = logging.getLogger("earthgrep.monitoring")
INTERVALS = {"cost": 86400, "guardduty": 900, "cloudtrail": 3600}
AWS_CONFIG = Config(connect_timeout=3, read_timeout=10, retries={"mode": "standard", "total_max_attempts": 3})
# Each CloudTrail request has at most two attempts (<30 seconds including backoff).
# The collection reserves this budget before starting another page.
AUDIT_CONFIG = Config(connect_timeout=3, read_timeout=10, retries={"mode": "standard", "total_max_attempts": 2})
AUDIT_MAX_PAGES = 200
AUDIT_MAX_SECONDS = 180
MONITOR_ROLE = "arn:aws:iam::094028239533:role/eg-monitoring-read"


class CollectionFailure(Exception):
    """Only the static exception code, never AWS response text, reaches the dashboard."""


class DetectorDisabled(CollectionFailure):
    """A configured detector is not actively monitoring; old counts are not coverage."""


class AuditPageLimitExceeded(CollectionFailure):
    """The bounded audit read is incomplete; never present partial totals as complete."""


class AuditWindowTimeout(CollectionFailure):
    """The bounded audit request budget is exhausted."""


class AuditCategoryRejected(CollectionFailure):
    """Unexpected event taxonomy must not reach the dashboard."""


def safe_error(exc: Exception) -> str:
    code = exc.response.get("Error", {}).get("Code", "AwsError") if isinstance(exc, ClientError) else type(exc).__name__
    return str(code) if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", str(code)) else "CollectionError"


def read_secret(name: str) -> str:
    """Docker secrets are preferred; never include secret contents in raised errors."""
    file = os.environ.get(f"{name}_FILE")
    value = Path(file).read_text().strip() if file else os.environ.get(name, "")
    if not value:
        raise ValueError(f"{name} is required")
    return value


def cost_rows(client: Any, now: datetime) -> list[tuple[date, Decimal, bool]]:
    # One month-to-date request per day, including today's estimated bucket if available.
    response = client.get_cost_and_usage(
        TimePeriod={
            "Start": now.date().replace(day=1).isoformat(),
            "End": (now.date() + timedelta(days=1)).isoformat(),
        },
        Granularity="DAILY",
        Metrics=["UnblendedCost"],
    )
    if response.get("NextPageToken"):
        raise CollectionFailure("Unexpected cost pagination")
    rows = []
    for item in response["ResultsByTime"]:
        amount = item["Total"]["UnblendedCost"]
        if amount["Unit"] != "USD":
            raise CollectionFailure("Unexpected billing currency")
        rows.append(
            (date.fromisoformat(item["TimePeriod"]["Start"]), Decimal(amount["Amount"]), bool(item["Estimated"]))
        )
    if not rows:
        raise CollectionFailure("No billing data returned")
    return rows


def finding_rows(client: Any, detector_id: str) -> list[tuple[str, int]]:
    if client.get_detector(DetectorId=detector_id).get("Status") != "ENABLED":
        raise DetectorDisabled("GuardDuty detector is not enabled")
    # Aggregate API: never fetch finding descriptions or identifiable resource details.
    result = client.get_findings_statistics(
        DetectorId=detector_id,
        FindingStatisticTypes=["COUNT_BY_SEVERITY"],
        FindingCriteria={"Criterion": {"service.archived": {"Eq": ["false"]}}},
    )
    counts = Counter({"critical": 0, "high": 0, "medium": 0, "low": 0, "informational": 0})
    for value, count in result["FindingStatistics"]["CountBySeverity"].items():
        severity = float(value)
        if not 0 <= severity <= 10:
            raise CollectionFailure("Unexpected severity")
        level = (
            "critical"
            if severity >= 9
            else "high"
            if severity >= 7
            else "medium"
            if severity >= 4
            else "low"
            if severity >= 1
            else "informational"
        )
        counts[level] += int(count)
    return sorted(counts.items())


def audit_rows(client: Any, now: datetime) -> list[tuple[str, str, int]]:
    # Regional management events, previous 24 hours. Not a complete multi-region security audit.
    counts: Counter[tuple[str, str]] = Counter()
    seen = set()
    token = None
    deadline = time.monotonic() + AUDIT_MAX_SECONDS
    for _ in range(AUDIT_MAX_PAGES):  # <=10,000 events; reaching either bound is an error, never a false green.
        if time.monotonic() + 30 >= deadline:
            raise AuditWindowTimeout("Audit request budget exhausted")
        args = {"StartTime": now - timedelta(days=1), "EndTime": now, "MaxResults": 50}
        if token:
            args["NextToken"] = token
        response = client.lookup_events(**args)
        for item in response.get("Events", []):
            if item["EventId"] in seen:
                continue
            seen.add(item["EventId"])
            source, name = item["EventSource"], item["EventName"]
            if not re.fullmatch(r"[A-Za-z0-9.-]{1,100}", source) or not re.fullmatch(r"[A-Za-z0-9_]{1,100}", name):
                raise AuditCategoryRejected("Unexpected event category")
            counts[(source, name)] += 1
        token = response.get("NextToken")
        if not token:
            return [(source, name, count) for (source, name), count in sorted(counts.items())]
        time.sleep(0.55)  # LookupEvents quota is two requests per second per account/region.
    raise AuditPageLimitExceeded("Audit pagination limit exceeded")


class Store:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def connect(self) -> Any:
        return psycopg.connect(self.dsn, connect_timeout=5, options="-c statement_timeout=5000 -c lock_timeout=500")

    def claim(self, source: str, now: datetime) -> bool:
        """Atomic persisted lease: concurrent collectors cannot multiply paid requests."""
        with self.connect() as conn:
            row = conn.execute(
                "INSERT INTO monitoring.collection_status(source,status,attempted_at,error_code) "
                "VALUES (%s,'error',%s,'CollectionInProgress') ON CONFLICT(source) DO UPDATE "
                "SET status='error', attempted_at=EXCLUDED.attempted_at,error_code='CollectionInProgress' "
                "WHERE monitoring.collection_status.attempted_at <= %s RETURNING source",
                (source, now, now - timedelta(seconds=INTERVALS[source])),
            ).fetchone()
        return row is not None

    def status(self, conn: Any, source: str, state: str, now: datetime, code: str | None) -> None:
        conn.execute(
            "INSERT INTO monitoring.collection_status(source,status,attempted_at,succeeded_at,error_code) "
            "VALUES (%s,%s,%s,%s,%s) ON CONFLICT(source) DO UPDATE SET status=EXCLUDED.status, "
            "attempted_at=EXCLUDED.attempted_at, error_code=EXCLUDED.error_code, "
            "succeeded_at=coalesce(EXCLUDED.succeeded_at,monitoring.collection_status.succeeded_at)",
            (source, state, now, now if state == "ok" else None, code),
        )

    def failed(self, source: str, now: datetime, code: str, disabled: bool = False) -> None:
        with self.connect() as conn:
            self.status(conn, source, "disabled" if disabled else "error", now, code)

    def save(self, source: str, rows: list, now: datetime) -> None:
        with self.connect() as conn:
            if source == "cost":
                with conn.cursor() as cur:
                    cur.executemany(
                        "INSERT INTO monitoring.aws_cost(date,amount_usd,estimated,collected_at) VALUES(%s,%s,%s,%s) "
                        "ON CONFLICT(date) DO UPDATE SET amount_usd=EXCLUDED.amount_usd, "
                        "estimated=EXCLUDED.estimated,collected_at=EXCLUDED.collected_at",
                        [(*row, now) for row in rows],
                    )
                conn.execute("DELETE FROM monitoring.aws_cost WHERE date < %s", (now.date() - timedelta(days=93),))
            elif source == "guardduty":
                conn.execute("DELETE FROM monitoring.security_counts")
                with conn.cursor() as cur:
                    cur.executemany(
                        "INSERT INTO monitoring.security_counts(severity,finding_count,collected_at) VALUES(%s,%s,%s)",
                        [(*row, now) for row in rows],
                    )
            elif source == "cloudtrail":
                conn.execute("DELETE FROM monitoring.audit_counts")
                with conn.cursor() as cur:
                    cur.executemany(
                        "INSERT INTO monitoring.audit_counts"
                        "(event_source,event_name,event_count,period_start,collected_at) "
                        "VALUES(%s,%s,%s,%s,%s)",
                        [(*row, now - timedelta(days=1), now) for row in rows],
                    )
            else:
                raise ValueError("Unknown collection source")
            self.status(conn, source, "ok", now, None)


def assumed_session(role_arn: str, region: str) -> Any:
    # Refresh once per source collection; instance role is the base credential, not Nic's admin profile.
    if role_arn != MONITOR_ROLE or region != "us-west-2":
        raise ValueError("Collector must use the Earthgrep monitoring role in us-west-2")
    if os.environ.get("MONITOR_AWS_DIRECT_ROLE", "false").lower() == "true":
        # Fresh Session rereads a mounted, renewed shared-credentials file each cycle.
        # Never silently accept a local administrator/profile as a direct source.
        session = boto3.Session(region_name=region)
        identity = session.client("sts", region_name=region, config=AWS_CONFIG).get_caller_identity()
        if identity.get("Account") != "094028239533" or not re.fullmatch(
            r"arn:aws:sts::094028239533:assumed-role/eg-monitoring-read/[A-Za-z0-9+=,.@_-]{2,64}",
            identity.get("Arn", ""),
        ):
            raise ValueError("Direct credentials must be the exact Earthgrep monitoring read role")
        return session
    result = boto3.client("sts", region_name=region, config=AWS_CONFIG).assume_role(
        RoleArn=role_arn, RoleSessionName="earthgrep-monitoring", DurationSeconds=900
    )["Credentials"]
    return boto3.Session(
        aws_access_key_id=result["AccessKeyId"],
        aws_secret_access_key=result["SecretAccessKey"],
        aws_session_token=result["SessionToken"],
        region_name=region,
    )


def collect(source: str, session: Any, detector: str, now: datetime) -> list:
    if source == "cost":
        return cost_rows(session.client("ce", region_name="us-east-1", config=AWS_CONFIG), now)
    if source == "guardduty":
        return finding_rows(session.client("guardduty", config=AWS_CONFIG), detector)
    if source == "cloudtrail":
        return audit_rows(session.client("cloudtrail", config=AUDIT_CONFIG), now)
    raise ValueError("Unknown collection source")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--once", action="store_true", help="One due-source pass; still honors persisted cost rate limit"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    store = Store(read_secret("MONITORING_DSN"))
    role = os.environ["MONITOR_AWS_ROLE_ARN"]
    region = os.environ.get("AWS_REGION", "us-west-2")
    if role != MONITOR_ROLE or region != "us-west-2":
        raise ValueError("Collector must use the Earthgrep monitoring role in us-west-2")
    detector = os.environ.get("MONITOR_GUARDDUTY_DETECTOR_ID", "")
    sources = os.environ.get("MONITOR_SOURCES", "cost,guardduty,cloudtrail").split(",")
    if not sources or any(source not in INTERVALS for source in sources):
        raise ValueError("MONITOR_SOURCES must contain known source names")
    while True:
        errors = False
        for source in sources:
            now = datetime.now(UTC)
            run_id = uuid.uuid4().hex
            try:
                if not store.claim(source, now):
                    continue
                if source == "guardduty" and not detector:
                    store.failed(source, now, "DetectorNotConfigured", disabled=True)
                    continue
                session = assumed_session(role, region)
                store.save(source, collect(source, session, detector, now), now)
                LOG.info(json.dumps({"run_id": run_id, "source": source, "status": "ok"}))
            except Exception as exc:
                disabled = isinstance(exc, DetectorDisabled)
                errors = errors or not disabled
                code = safe_error(exc)
                try:
                    store.failed(source, now, code, disabled=disabled)
                except Exception:
                    code = "MonitoringStoreUnavailable"
                    errors, disabled = True, False
                LOG.error(
                    json.dumps(
                        {
                            "run_id": run_id,
                            "source": source,
                            "status": "disabled" if disabled else "error",
                            "error_code": code,
                        }
                    )
                )
        if args.once:
            raise SystemExit(1 if errors else 0)
        time.sleep(60)


if __name__ == "__main__":
    main()
