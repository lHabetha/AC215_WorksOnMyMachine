from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import Mock

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.stub import Stubber

from collector import (
    AUDIT_MAX_PAGES,
    MONITOR_ROLE,
    AuditPageLimitExceeded,
    AuditWindowTimeout,
    CollectionFailure,
    DetectorDisabled,
    assumed_session,
    audit_rows,
    cost_rows,
    finding_rows,
    fleet_rows,
    main,
    safe_error,
)

NOW = datetime(2026, 11, 5, 12, tzinfo=UTC)


def client(name):
    return boto3.client(name, region_name="us-west-2", aws_access_key_id="testing", aws_secret_access_key="testing")


def test_daily_cost_request_and_decimal_precision():
    api = client("ce")
    with Stubber(api) as stub:
        stub.add_response(
            "get_cost_and_usage",
            {
                "ResultsByTime": [
                    {
                        "TimePeriod": {"Start": "2026-11-01", "End": "2026-11-02"},
                        "Total": {"UnblendedCost": {"Amount": "0.123456", "Unit": "USD"}},
                        "Estimated": True,
                    }
                ]
            },
            {
                "TimePeriod": {"Start": "2026-11-01", "End": "2026-11-06"},
                "Granularity": "DAILY",
                "Metrics": ["UnblendedCost"],
            },
        )
        rows = cost_rows(api, NOW)
    assert rows[0][1:] == (Decimal("0.123456"), True)


@pytest.mark.parametrize(
    "response",
    [
        {"ResultsByTime": []},
        {"ResultsByTime": [], "NextPageToken": "next"},
        {"ResultsByTime": [{"Total": {"UnblendedCost": {"Amount": "1", "Unit": "EUR"}}}]},
    ],
)
def test_cost_missing_partial_or_non_usd_is_not_success(response):
    with pytest.raises(CollectionFailure):
        cost_rows(Mock(get_cost_and_usage=Mock(return_value=response)), NOW)


def test_guardduty_uses_aggregate_api_and_preserves_critical_band():
    api = client("guardduty")
    detector = "a" * 32
    with Stubber(api) as stub:
        stub.add_response("get_detector", {"Status": "ENABLED", "ServiceRole": "testing"}, {"DetectorId": detector})
        stub.add_response(
            "get_findings_statistics",
            {
                "FindingStatistics": {"CountBySeverity": {"9": 1, "8": 2, "5": 3, "2": 4, "0": 5}},
            },
            {
                "DetectorId": detector,
                "FindingStatisticTypes": ["COUNT_BY_SEVERITY"],
                "FindingCriteria": {"Criterion": {"service.archived": {"Eq": ["false"]}}},
            },
        )
        rows = dict(finding_rows(api, detector))
    assert rows == {"critical": 1, "high": 2, "medium": 3, "low": 4, "informational": 5}


def test_disabled_detector_never_becomes_zero_findings():
    api = Mock(get_detector=Mock(return_value={"Status": "DISABLED"}))
    with pytest.raises(DetectorDisabled):
        finding_rows(api, "a" * 32)
    api.get_findings_statistics.assert_not_called()


def test_cloudtrail_paginates_deduplicates_and_never_retains_identity(monkeypatch):
    monkeypatch.setattr("collector.time.sleep", lambda _: None)
    event = {
        "EventId": "id1",
        "EventName": "DescribeInstances",
        "EventSource": "ec2.amazonaws.com",
        "Username": "PRIVATE-email",
        "CloudTrailEvent": '{"secret":"PRIVATE"}',
    }
    api = Mock(
        lookup_events=Mock(
            side_effect=[
                {"Events": [event], "NextToken": "next"},
                {"Events": [event, dict(event, EventId="id2")]},
            ]
        )
    )
    assert audit_rows(api, NOW) == [("ec2.amazonaws.com", "DescribeInstances", 2)]
    assert api.lookup_events.call_args.kwargs["NextToken"] == "next"


def test_cloudtrail_truncation_is_error_not_zero_findings(monkeypatch):
    monkeypatch.setattr("collector.time.sleep", lambda _: None)
    api = Mock(lookup_events=Mock(return_value={"Events": [], "NextToken": "again"}))
    with pytest.raises(AuditPageLimitExceeded):
        audit_rows(api, NOW)
    assert api.lookup_events.call_count == AUDIT_MAX_PAGES


def test_cloudtrail_continues_beyond_previous_twenty_page_limit(monkeypatch):
    monkeypatch.setattr("collector.time.sleep", lambda _: None)
    pages = [{"Events": [], "NextToken": str(i)} for i in range(25)] + [{"Events": []}]
    api = Mock(lookup_events=Mock(side_effect=pages))
    assert audit_rows(api, NOW) == []
    assert api.lookup_events.call_count == 26


def test_cloudtrail_reserves_request_budget_and_stops_before_next_page(monkeypatch):
    monkeypatch.setattr("collector.time.sleep", lambda _: None)
    monkeypatch.setattr("collector.time.monotonic", Mock(side_effect=[0, 1, 151]))
    api = Mock(lookup_events=Mock(return_value={"Events": [], "NextToken": "next"}))
    with pytest.raises(AuditWindowTimeout):
        audit_rows(api, NOW)
    assert api.lookup_events.call_count == 1


def test_empty_audit_window_is_valid_when_api_completed():
    assert audit_rows(Mock(lookup_events=Mock(return_value={"Events": []})), NOW) == []


def test_failure_messages_and_credentials_are_never_exposed():
    error = ClientError({"Error": {"Code": "AccessDeniedException", "Message": "PRIVATE-credential"}}, "LookupEvents")
    assert safe_error(error) == "AccessDeniedException"
    assert safe_error(ValueError("postgresql://secret:password@host")) == "ValueError"
    error = ClientError({"Error": {"Code": "secret token", "Message": "PRIVATE"}}, "LookupEvents")
    assert safe_error(error) == "CollectionError"


def test_unexpected_cloudtrail_category_does_not_enter_dashboard():
    event = {"EventId": "id1", "EventName": "<script>PRIVATE</script>", "EventSource": "ec2.amazonaws.com"}
    with pytest.raises(CollectionFailure):
        audit_rows(Mock(lookup_events=Mock(return_value={"Events": [event]})), NOW)


@pytest.mark.parametrize(
    "role,region",
    [
        ("arn:aws:iam::111111111111:role/eg-monitoring-read", "us-west-2"),
        ("arn:aws:iam::094028239533:role/eg-admin-nic", "us-west-2"),
        (MONITOR_ROLE, "us-east-1"),
    ],
)
def test_wrong_account_role_or_region_fails_before_network(monkeypatch, role, region):
    aws_client = Mock()
    monkeypatch.setattr("collector.boto3.client", aws_client)
    with pytest.raises(ValueError):
        assumed_session(role, region)
    aws_client.assert_not_called()


@pytest.mark.parametrize(
    "account,arn",
    [
        ("111111111111", "arn:aws:sts::111111111111:assumed-role/eg-monitoring-read/test"),
        ("094028239533", "arn:aws:sts::094028239533:assumed-role/eg-admin-nic/test"),
        ("094028239533", "arn:aws:iam::094028239533:user/admin"),
        ("094028239533", "arn:aws:sts::094028239533:assumed-role/eg-monitoring-read-extra/test"),
    ],
)
def test_direct_role_rejects_admin_wrong_account_and_similar_role(monkeypatch, account, arn):
    monkeypatch.setenv("MONITOR_AWS_DIRECT_ROLE", "true")
    sts = Mock(get_caller_identity=Mock(return_value={"Account": account, "Arn": arn}))
    session = Mock(client=Mock(return_value=sts))
    monkeypatch.setattr("collector.boto3.Session", Mock(return_value=session))
    with pytest.raises(ValueError, match="exact Earthgrep monitoring"):
        assumed_session(MONITOR_ROLE, "us-west-2")
    sts.assume_role.assert_not_called()


def test_direct_role_uses_fresh_session_and_verifies_each_collection(monkeypatch):
    monkeypatch.setenv("MONITOR_AWS_DIRECT_ROLE", "true")
    sessions = []
    for name in ["first", "renewed"]:
        sts = Mock(
            get_caller_identity=Mock(
                return_value={
                    "Account": "094028239533",
                    "Arn": f"arn:aws:sts::094028239533:assumed-role/eg-monitoring-read/{name}",
                }
            )
        )
        sessions.append(Mock(client=Mock(return_value=sts)))
    factory = Mock(side_effect=sessions)
    monkeypatch.setattr("collector.boto3.Session", factory)
    for session in sessions:
        assert assumed_session(MONITOR_ROLE, "us-west-2") is session
        session.client.return_value.get_caller_identity.assert_called_once()
        session.client.return_value.assume_role.assert_not_called()
    assert factory.call_count == 2


def test_default_host_mode_still_assumes_the_restricted_role(monkeypatch):
    monkeypatch.delenv("MONITOR_AWS_DIRECT_ROLE", raising=False)
    sts = Mock(
        assume_role=Mock(
            return_value={
                "Credentials": {
                    "AccessKeyId": "testing",
                    "SecretAccessKey": "testing",
                    "SessionToken": "testing",
                }
            }
        )
    )
    monkeypatch.setattr("collector.boto3.client", Mock(return_value=sts))
    session_factory = Mock()
    monkeypatch.setattr("collector.boto3.Session", session_factory)
    assert assumed_session(MONITOR_ROLE, "us-west-2") is session_factory.return_value
    sts.assume_role.assert_called_once_with(
        RoleArn=MONITOR_ROLE,
        RoleSessionName="earthgrep-monitoring",
        DurationSeconds=900,
    )
    sts.get_caller_identity.assert_not_called()


def test_disabled_detector_is_persisted_as_disabled_without_clearing_old_snapshot(monkeypatch):
    monkeypatch.setattr("sys.argv", ["collector.py", "--once"])
    monkeypatch.setenv("MONITOR_AWS_ROLE_ARN", MONITOR_ROLE)
    monkeypatch.setenv("MONITOR_SOURCES", "guardduty")
    monkeypatch.setenv("MONITOR_GUARDDUTY_DETECTOR_ID", "a" * 32)
    monkeypatch.setattr("collector.read_secret", lambda _: "not-a-real-dsn")
    store = Mock(claim=Mock(return_value=True))
    monkeypatch.setattr("collector.Store", Mock(return_value=store))
    monkeypatch.setattr("collector.assumed_session", Mock(return_value=Mock()))
    monkeypatch.setattr("collector.collect", Mock(side_effect=DetectorDisabled()))
    with pytest.raises(SystemExit) as result:
        main()
    assert result.value.code == 0
    store.save.assert_not_called()
    assert store.failed.call_args.kwargs == {"disabled": True}
    assert store.failed.call_args.args[-1] == "DetectorDisabled"


@pytest.mark.parametrize("fails,expected_exit", [(True, 1), (False, 0)])
def test_once_exit_status_matches_collection_outcome(monkeypatch, fails, expected_exit):
    monkeypatch.setattr("sys.argv", ["collector.py", "--once"])
    monkeypatch.setenv("MONITOR_AWS_ROLE_ARN", MONITOR_ROLE)
    monkeypatch.setenv("AWS_REGION", "us-west-2")
    monkeypatch.setenv("MONITOR_SOURCES", "cost")
    monkeypatch.setattr("collector.read_secret", lambda _: "not-a-real-dsn")
    store = Mock(claim=Mock(return_value=True))
    monkeypatch.setattr("collector.Store", Mock(return_value=store))
    monkeypatch.setattr("collector.assumed_session", Mock(return_value=Mock()))
    monkeypatch.setattr(
        "collector.collect", Mock(side_effect=ValueError("PRIVATE") if fails else None, return_value=[])
    )
    with pytest.raises(SystemExit) as result:
        main()
    assert result.value.code == expected_exit
    if fails:
        store.save.assert_not_called()
        assert store.failed.call_args.args[-1] == "ValueError"
    else:
        store.save.assert_called_once()


def _dims(**pairs):
    return [{"Name": k, "Value": v} for k, v in pairs.items()]


def test_fleet_lists_every_project_vm_with_size_cpu_ram_disk_and_buckets():
    ec2, cw = client("ec2"), client("cloudwatch")
    launched = datetime(2026, 11, 1, tzinfo=UTC)
    with Stubber(ec2) as e, Stubber(cw) as c:
        e.add_response(
            "describe_instances",
            {
                "Reservations": [
                    {
                        "Instances": [
                            {
                                "InstanceId": "i-0123456789abcdef0",
                                "InstanceType": "r7i.xlarge",
                                "State": {"Name": "running"},
                                "LaunchTime": launched,
                                "Tags": [{"Key": "Name", "Value": "eg-data"}],
                            },
                            {
                                "InstanceId": "i-0fedcba9876543210",
                                "InstanceType": "t3.large",
                                "State": {"Name": "stopped"},
                                "Tags": [{"Key": "Name", "Value": "bad name; DROP"}],
                            },
                        ]
                    }
                ],
                "NextToken": "page2",
            },
            {
                "Filters": [
                    {"Name": "tag:Project", "Values": ["earthgrep"]},
                    {"Name": "instance-state-name", "Values": ["pending", "running", "stopping", "stopped"]},
                ],
                "MaxResults": 100,
            },
        )
        e.add_response(
            "describe_instances",
            {"Reservations": []},
            {
                "Filters": [
                    {"Name": "tag:Project", "Values": ["earthgrep"]},
                    {"Name": "instance-state-name", "Values": ["pending", "running", "stopping", "stopped"]},
                ],
                "MaxResults": 100,
                "NextToken": "page2",
            },
        )
        e.add_response(
            "describe_instance_types",
            {
                "InstanceTypes": [
                    {"InstanceType": "r7i.xlarge", "VCpuInfo": {"DefaultVCpus": 4}, "MemoryInfo": {"SizeInMiB": 32768}},
                    {"InstanceType": "t3.large", "VCpuInfo": {"DefaultVCpus": 2}, "MemoryInfo": {"SizeInMiB": 8192}},
                ]
            },
            {"InstanceTypes": ["r7i.xlarge", "t3.large"]},
        )
        root = _dims(InstanceId="i-0123456789abcdef0", path="/", fstype="xfs")
        c.add_response(
            "list_metrics",
            {
                "Metrics": [
                    {
                        "Namespace": "Earthgrep/Host",
                        "MetricName": "mem_used_percent",
                        "Dimensions": _dims(InstanceId="i-0123456789abcdef0"),
                    },
                    {"Namespace": "Earthgrep/Host", "MetricName": "disk_used_percent", "Dimensions": root},
                    {"Namespace": "Earthgrep/Host", "MetricName": "disk_total", "Dimensions": root},
                    # stopped VM, foreign dimension set and unsafe path are all ignored
                    {
                        "Namespace": "Earthgrep/Host",
                        "MetricName": "mem_used_percent",
                        "Dimensions": _dims(InstanceId="i-0fedcba9876543210"),
                    },
                    {
                        "Namespace": "Earthgrep/Host",
                        "MetricName": "mem_used_percent",
                        "Dimensions": _dims(InstanceId="i-0123456789abcdef0", host="x"),
                    },
                    {
                        "Namespace": "Earthgrep/Host",
                        "MetricName": "disk_used_percent",
                        "Dimensions": _dims(InstanceId="i-0123456789abcdef0", path="/a b", fstype="xfs"),
                    },
                ]
            },
            {"Namespace": "Earthgrep/Host", "RecentlyActive": "PT3H"},
        )
        older, newer = datetime(2026, 11, 5, 11, 45, tzinfo=UTC), datetime(2026, 11, 5, 11, 55, tzinfo=UTC)
        c.add_response(
            "get_metric_data",
            {
                "MetricDataResults": [
                    {"Id": "q0", "Timestamps": [newer, older], "Values": [37.5, 10.0]},
                    {"Id": "q1", "Timestamps": [newer], "Values": [61.0]},
                    {"Id": "q2", "Timestamps": [newer], "Values": [44.0]},
                    {"Id": "q3", "Timestamps": [newer], "Values": [1.0e11]},
                ]
            },
        )
        bucket = _dims(BucketName="earthgrep-data-1-usw2", StorageType="StandardStorage")
        c.add_response(
            "list_metrics",
            {"Metrics": [{"Namespace": "AWS/S3", "MetricName": "BucketSizeBytes", "Dimensions": bucket}]},
            {"Namespace": "AWS/S3", "MetricName": "BucketSizeBytes"},
        )
        c.add_response(
            "list_metrics",
            {
                "Metrics": [
                    {
                        "Namespace": "AWS/S3",
                        "MetricName": "NumberOfObjects",
                        "Dimensions": _dims(BucketName="earthgrep-data-1-usw2", StorageType="AllStorageTypes"),
                    },
                ]
            },
            {"Namespace": "AWS/S3", "MetricName": "NumberOfObjects"},
        )
        day = datetime(2026, 11, 4, tzinfo=UTC)
        c.add_response(
            "get_metric_data",
            {
                "MetricDataResults": [
                    {"Id": "b0", "Timestamps": [day], "Values": [2.5e12]},
                    {"Id": "b1", "Timestamps": [day], "Values": [1234.0]},
                ]
            },
        )
        rows = fleet_rows(ec2, cw, NOW)
    assert rows["instances"] == [
        ("i-0123456789abcdef0", "eg-data", "r7i.xlarge", "running", 4, 32768, launched),
        ("i-0fedcba9876543210", "i-0fedcba9876543210", "t3.large", "stopped", 2, 8192, None),
    ]
    assert rows["samples"] == [
        ("i-0123456789abcdef0", "eg-data", "cpu_percent", "", 37.5),
        ("i-0123456789abcdef0", "eg-data", "mem_used_percent", "", 61.0),
        ("i-0123456789abcdef0", "eg-data", "disk_used_percent", "/", 44.0),
        ("i-0123456789abcdef0", "eg-data", "disk_total_bytes", "/", 1.0e11),
    ]
    assert rows["buckets"] == [
        ("earthgrep-data-1-usw2", "AllStorageTypes", None, 1234.0, day),
        ("earthgrep-data-1-usw2", "StandardStorage", 2.5e12, None, day),
    ]


def test_fleet_with_no_vms_is_an_empty_snapshot_not_a_failure():
    ec2, cw = client("ec2"), client("cloudwatch")
    with Stubber(ec2) as e, Stubber(cw) as c:
        e.add_response("describe_instances", {"Reservations": []})
        c.add_response("list_metrics", {"Metrics": []})
        c.add_response("list_metrics", {"Metrics": []})
        c.add_response("list_metrics", {"Metrics": []})
        rows = fleet_rows(ec2, cw, NOW)
    assert rows == {"instances": [], "samples": [], "buckets": []}


def test_fleet_endless_pagination_is_an_error():
    ec2 = Mock()
    ec2.describe_instances.return_value = {"Reservations": [], "NextToken": "again"}
    with pytest.raises(CollectionFailure):
        fleet_rows(ec2, Mock(), NOW)
