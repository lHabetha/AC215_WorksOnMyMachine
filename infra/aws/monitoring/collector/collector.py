"""Bounded, read-only AWS collection into a separate monitoring database.

Never runs in an agent/API request. No prompts, CloudTrail raw events, IPs, emails,
or exception messages are persisted. The only resource names stored are the fleet's own
VM Name tags, drive mount paths and bucket names (Linus, 6 Nov 2026: one view of every VM
and bucket), each checked against a strict pattern. The PostgreSQL writer cannot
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
INTERVALS = {"cost": 86400, "guardduty": 900, "cloudtrail": 3600, "fleet": 300}
AWS_CONFIG = Config(connect_timeout=3, read_timeout=10, retries={"mode": "standard", "total_max_attempts": 3})
# Each CloudTrail request has at most two attempts (<30 seconds including backoff).
# The collection reserves this budget before starting another page.
AUDIT_CONFIG = Config(connect_timeout=3, read_timeout=10, retries={"mode": "standard", "total_max_attempts": 2})
AUDIT_MAX_PAGES = 200
AUDIT_MAX_SECONDS = 180
MONITOR_ROLE = "arn:aws:iam::094028239533:role/eg-monitoring-read"
# Fleet: every VM tagged Project=earthgrep (infra/aws/common.py tags(); history builds tag themselves), the
# CloudWatch agent's RAM/disk metrics (monitoring/cloudwatch-agent.json) and S3's daily bucket size metrics.
FLEET_STATES = ["pending", "running", "stopping", "stopped"]
FLEET_HISTORY_DAYS = 14
FLEET_MAX_PAGES = 20
AGENT_NAMESPACE = "Earthgrep/Host"
# agent metric -> (stored name, dimensions it must have exactly, statistic)
AGENT_METRICS = {
    "mem_used_percent": ("mem_used_percent", {"InstanceId"}, "Average"),
    "disk_used_percent": ("disk_used_percent", {"InstanceId", "path", "fstype"}, "Average"),
    "disk_total": ("disk_total_bytes", {"InstanceId", "path", "fstype"}, "Maximum"),
}
NAME_PATTERN = r"[A-Za-z0-9._-]{1,64}"
PATH_PATTERN = r"/[A-Za-z0-9._/-]{0,127}"
BUCKET_PATTERN = r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]"
STORAGE_TYPE_PATTERN = r"[A-Za-z]{1,40}"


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


def _pages(call: Any, key: str, **args: Any) -> list:
    """Bounded manual pagination (no paginator objects, so the IAM review test sees every API call)."""
    items: list = []
    for _ in range(FLEET_MAX_PAGES):
        response = call(**args)
        items.extend(response.get(key, []))
        token = response.get("NextToken")
        if not token:
            return items
        args["NextToken"] = token
    raise CollectionFailure("Fleet pagination limit exceeded")


def _latest(cloudwatch: Any, queries: list[tuple[str, dict, str]], start: datetime, end: datetime, period: int) -> dict:
    """Newest datapoint per query id from GetMetricData (<=500 queries per request)."""
    found: dict[str, tuple[datetime, float]] = {}
    for offset in range(0, len(queries), 500):
        batch = [
            {"Id": qid, "MetricStat": {"Metric": metric, "Period": period, "Stat": stat}, "ReturnData": True}
            for qid, metric, stat in queries[offset : offset + 500]
        ]
        results = _pages(
            cloudwatch.get_metric_data,
            "MetricDataResults",
            MetricDataQueries=batch,
            StartTime=start,
            EndTime=end,
            ScanBy="TimestampDescending",
        )
        for result in results:
            for stamp, value in zip(result.get("Timestamps", []), result.get("Values", []), strict=False):
                if (
                    isinstance(value, (int, float))
                    and value == value
                    and (result["Id"] not in found or stamp > found[result["Id"]][0])
                ):
                    found[result["Id"]] = (stamp, float(value))
    return found


def fleet_rows(ec2: Any, cloudwatch: Any, now: datetime) -> dict[str, list]:
    """Every project VM with type, size, CPU, RAM and per-drive disk, plus every bucket's size."""
    reservations = _pages(
        ec2.describe_instances,
        "Reservations",
        Filters=[
            {"Name": "tag:Project", "Values": ["earthgrep"]},
            {"Name": "instance-state-name", "Values": FLEET_STATES},
        ],
        MaxResults=100,
    )
    instances = []
    for item in (i for r in reservations for i in r.get("Instances", [])):
        tags = {t.get("Key"): t.get("Value", "") for t in item.get("Tags", [])}
        name = tags.get("Name", "")
        if not re.fullmatch(r"i-[0-9a-f]{8,17}", item["InstanceId"]):
            raise CollectionFailure("Unexpected instance id")
        instances.append(
            {
                "id": item["InstanceId"],
                "name": name if re.fullmatch(NAME_PATTERN, name) else item["InstanceId"],
                "type": item["InstanceType"],
                "state": item["State"]["Name"],
                "launched_at": item.get("LaunchTime"),
            }
        )
    sizes: dict[str, tuple[int, int]] = {}
    types = sorted({i["type"] for i in instances})
    for offset in range(0, len(types), 100):
        for kind in ec2.describe_instance_types(InstanceTypes=types[offset : offset + 100])["InstanceTypes"]:
            sizes[kind["InstanceType"]] = (kind["VCpuInfo"]["DefaultVCpus"], kind["MemoryInfo"]["SizeInMiB"])
    names = {i["id"]: i["name"] for i in instances if i["state"] == "running"}

    queries: list[tuple[str, dict, str]] = []
    meaning: dict[str, tuple[str, str, str]] = {}  # query id -> (instance, metric, path)

    def add(instance: str, metric: str, path: str, cw_metric: dict, stat: str) -> None:
        qid = f"q{len(queries)}"
        queries.append((qid, cw_metric, stat))
        meaning[qid] = (instance, metric, path)

    for instance in names:
        add(
            instance,
            "cpu_percent",
            "",
            {
                "Namespace": "AWS/EC2",
                "MetricName": "CPUUtilization",
                "Dimensions": [{"Name": "InstanceId", "Value": instance}],
            },
            "Average",
        )
    for metric in _pages(cloudwatch.list_metrics, "Metrics", Namespace=AGENT_NAMESPACE, RecentlyActive="PT3H"):
        spec = AGENT_METRICS.get(metric.get("MetricName", ""))
        dims = {d["Name"]: d["Value"] for d in metric.get("Dimensions", [])}
        if not spec or set(dims) != spec[1] or dims["InstanceId"] not in names:
            continue
        path = dims.get("path", "")
        if path and not re.fullmatch(PATH_PATTERN, path):
            continue
        add(dims["InstanceId"], spec[0], path, metric, spec[2])
    latest = _latest(cloudwatch, queries, now - timedelta(minutes=20), now, 300)
    samples = [(*meaning[qid], value) for qid, (_, value) in sorted(latest.items(), key=lambda x: int(x[0][1:]))]

    bucket_queries: list[tuple[str, dict, str]] = []
    bucket_meaning: dict[str, tuple[str, str, str]] = {}
    for metric_name in ("BucketSizeBytes", "NumberOfObjects"):
        for metric in _pages(cloudwatch.list_metrics, "Metrics", Namespace="AWS/S3", MetricName=metric_name):
            dims = {d["Name"]: d["Value"] for d in metric.get("Dimensions", [])}
            bucket, storage = dims.get("BucketName", ""), dims.get("StorageType", "")
            if set(dims) != {"BucketName", "StorageType"} or not (
                re.fullmatch(BUCKET_PATTERN, bucket) and re.fullmatch(STORAGE_TYPE_PATTERN, storage)
            ):
                continue
            qid = f"b{len(bucket_queries)}"
            bucket_queries.append((qid, metric, "Average"))
            bucket_meaning[qid] = (bucket, storage, metric_name)
    sizes_by_bucket: dict[tuple[str, str], dict] = {}
    for qid, (stamp, value) in _latest(cloudwatch, bucket_queries, now - timedelta(days=3), now, 86400).items():
        bucket, storage, metric_name = bucket_meaning[qid]
        row = sizes_by_bucket.setdefault((bucket, storage), {"bytes": None, "objects": None, "at": stamp})
        row["bytes" if metric_name == "BucketSizeBytes" else "objects"] = value
        row["at"] = max(row["at"], stamp)
    buckets = [
        (bucket, storage, row["bytes"], row["objects"], row["at"])
        for (bucket, storage), row in sorted(sizes_by_bucket.items())
    ]
    return {
        "instances": [
            (i["id"], i["name"], i["type"], i["state"], *sizes.get(i["type"], (None, None)), i["launched_at"])
            for i in instances
        ],
        "samples": [(instance, names[instance], metric, path, value) for instance, metric, path, value in samples],
        "buckets": buckets,
    }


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

    def save(self, source: str, rows: Any, now: datetime) -> None:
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
            elif source == "fleet":
                conn.execute("DELETE FROM monitoring.fleet_instances")
                conn.execute("DELETE FROM monitoring.bucket_sizes")
                conn.execute(
                    "DELETE FROM monitoring.fleet_samples WHERE sampled_at < %s",
                    (now - timedelta(days=FLEET_HISTORY_DAYS),),
                )
                with conn.cursor() as cur:
                    cur.executemany(
                        "INSERT INTO monitoring.fleet_instances"
                        "(instance_id,name,instance_type,state,vcpus,memory_mib,launched_at,collected_at) "
                        "VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
                        [(*row, now) for row in rows["instances"]],
                    )
                    cur.executemany(
                        "INSERT INTO monitoring.fleet_samples(sampled_at,instance_id,name,metric,path,value) "
                        "VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                        [(now, *row) for row in rows["samples"]],
                    )
                    cur.executemany(
                        "INSERT INTO monitoring.bucket_sizes"
                        "(bucket,storage_type,size_bytes,object_count,measured_at,collected_at) "
                        "VALUES(%s,%s,%s,%s,%s,%s)",
                        [(*row, now) for row in rows["buckets"]],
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
    if source == "fleet":
        return fleet_rows(
            session.client("ec2", config=AWS_CONFIG), session.client("cloudwatch", config=AWS_CONFIG), now
        )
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
    sources = os.environ.get("MONITOR_SOURCES", "cost,guardduty,cloudtrail,fleet").split(",")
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
