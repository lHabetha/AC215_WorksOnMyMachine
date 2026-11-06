"""Exercise actual provider argument serialization with Pulumi mocks, without AWS credentials."""

import ast
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent


def record(config: dict[str, Any]) -> dict[str, Any]:
    result = subprocess.run(
        [sys.executable, str(HERE / "record_program.py"), json.dumps(config)],
        capture_output=True,
        text=True,
        timeout=90,
        check=True,
    )
    return json.loads(result.stdout.strip().splitlines()[-1])


class MonitoringInfrastructureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.enabled = record({"monitoringEnabled": True, "monitoringInstances": {"eg-data": "i-0123456789abcdef0"}})
        cls.full = record(
            {
                "monitoringEnabled": True,
                "monitoringGuardDutyMode": "create",
                "monitoringNoExistingDetectorConfirmed": True,
                "monitoringCreateTrail": True,
                "monitoringNoExistingTrailConfirmed": True,
            }
        )

    def test_disabled_is_noop_without_aws_invokes(self) -> None:
        result = record({})
        assert result["calls"] == []
        assert [r for r in result["resources"] if r["type"].startswith("aws:")] == []

    def test_no_host_or_network_mutation_and_no_default_subscriptions(self) -> None:
        types = [r["type"] for r in self.enabled["resources"]]
        assert not any(t.startswith("aws:ec2/") for t in types)
        assert "aws:sns/topicSubscription:TopicSubscription" not in types
        assert "aws:cloudtrail/trail:Trail" not in types
        assert "aws:guardduty/detector:Detector" not in types

    def test_access_route_opens_only_grafana_from_the_app_group(self) -> None:
        result = record(
            {
                "monitoringEnabled": True,
                "monitoringInstances": {"eg-data": "i-0123456789abcdef0"},
                "monitoringAccessRoute": True,
            }
        )
        ec2 = [r for r in result["resources"] if r["type"].startswith(("aws:ec2/", "aws:vpc/"))]
        assert [r["type"] for r in ec2] == ["aws:vpc/securityGroupIngressRule:SecurityGroupIngressRule"]
        rule = ec2[0]["inputs"]
        assert rule["securityGroupId"] == "sg-eg-data"
        assert rule["referencedSecurityGroupId"] == "sg-eg-app"
        assert (rule["fromPort"], rule["toPort"], rule["ipProtocol"]) == (3300, 3300, "tcp")
        assert "cidrIpv4" not in rule
        assert "cidrIpv6" not in rule
        # EC2 rejects other characters in rule descriptions (InvalidParameterValue), e.g. an apostrophe.
        assert re.fullmatch(r"[a-zA-Z0-9. _\-:/()#,@\[\]+=&;{}!$*]{0,255}", rule["description"])

    def test_fleet_agent_is_one_capped_daily_association_with_the_repo_config(self) -> None:
        result = record(
            {
                "monitoringEnabled": True,
                "monitoringInstances": {"eg-data": "i-0123456789abcdef0"},
                "monitoringFleetAgent": True,
                "monitoringAgentRoles": ["eg-lab-luka", "eg-research"],
            }
        )
        by_type: dict[str, list[dict]] = {}
        for r in result["resources"]:
            by_type.setdefault(r["type"], []).append(r)
        (parameter,) = by_type["aws:ssm/parameter:Parameter"]
        assert parameter["inputs"]["name"] == "AmazonCloudWatch-earthgrep"
        config = json.loads((HERE.parent / "monitoring/cloudwatch-agent.json").read_text())
        assert json.loads(parameter["inputs"]["insecureValue"]) == config
        assert len(parameter["inputs"]["insecureValue"]) < 4096  # Standard tier
        (association,) = by_type["aws:ssm/association:Association"]
        inputs = association["inputs"]
        assert inputs["name"] == "AWS-RunShellScript"
        assert inputs["targets"] == [{"key": "tag:Project", "values": ["earthgrep"]}]
        assert inputs["scheduleExpression"] == "rate(1 day)"
        assert inputs["maxConcurrency"] == "1"
        script = inputs["parameters"]["commands"]
        assert "ssm:AmazonCloudWatch-earthgrep" in script
        assert "CPUQuota=10%%" in script
        attachments = by_type["aws:iam/rolePolicyAttachment:RolePolicyAttachment"]
        assert sorted(a["inputs"]["role"] for a in attachments) == ["eg-lab-luka", "eg-research"]
        assert {a["inputs"]["policyArn"] for a in attachments} == {
            "arn:aws:iam::aws:policy/CloudWatchAgentServerPolicy"
        }
        assert not any(t.startswith(("aws:ec2/", "aws:vpc/")) for t in by_type)

    def test_agent_roles_must_be_earthgrep_role_names(self) -> None:
        result = record({"monitoringEnabled": True, "monitoringFleetAgent": True, "monitoringAgentRoles": ["admin"]})
        assert "monitoringAgentRoles" in result["error"]

    def test_reader_cannot_read_secrets_or_write_and_only_data_can_assume(self) -> None:
        role = next(
            r
            for r in self.enabled["resources"]
            if r["type"] == "aws:iam/role:Role" and r["name"] == "eg-monitoring-read"
        )
        trust = json.loads(role["inputs"]["assumeRolePolicy"])["Statement"]
        assert trust[0]["Principal"] == {"AWS": "arn:aws:iam::094028239533:role/eg-data"}
        policy = next(
            r
            for r in self.enabled["resources"]
            if r["name"] == "eg-monitoring-read" and r["type"] == "aws:iam/rolePolicy:RolePolicy"
        )
        actions = [a for s in json.loads(policy["inputs"]["policy"])["Statement"] for a in s["Action"]]
        assert not any("secretsmanager:" in a or ":Put" in a or ":Delete" in a or a == "*" for a in actions)
        assert "ce:GetCostAndUsage" in actions
        assert "guardduty:GetFindingsStatistics" in actions
        assert "guardduty:GetFindings" not in actions

    def test_alarms_distinguish_missing_from_healthy(self) -> None:
        alarms = [
            r["inputs"] for r in self.enabled["resources"] if r["type"] == "aws:cloudwatch/metricAlarm:MetricAlarm"
        ]
        assert len(alarms) == 3
        for alarm in alarms:
            assert alarm["treatMissingData"] == "missing"
            assert alarm["dimensions"] == {"InstanceId": "i-0123456789abcdef0"}
            assert alarm["insufficientDataActions"]
            assert alarm["period"] >= 60

    def test_eventbridge_delivery_uses_rule_scoped_execution_role(self) -> None:
        role = next(
            r
            for r in self.enabled["resources"]
            if r["type"] == "aws:iam/role:Role" and r["name"] == "eg-monitoring-events"
        )
        trust = json.loads(role["inputs"]["assumeRolePolicy"])["Statement"][0]
        assert trust["Condition"]["StringEquals"]["aws:SourceAccount"] == "094028239533"
        assert trust["Condition"]["ArnEquals"]["aws:SourceArn"].endswith("eg-monitoring-guardduty")
        target = next(r for r in self.enabled["resources"] if r["type"] == "aws:cloudwatch/eventTarget:EventTarget")
        assert target["inputs"]["roleArn"].endswith("eg-monitoring-events")
        assert "inputPaths" in target["inputs"]["inputTransformer"]

    def test_security_resources_require_explicit_inventory_confirmation(self) -> None:
        for config in (
            {"monitoringCreateTrail": True},
            {"monitoringGuardDutyMode": "create"},
            {"monitoringGuardDutyMode": "existing"},
            {"monitoringLogRetentionDays": 365},
        ):
            result = record({"monitoringEnabled": True, **config})
            assert "error" in result
            assert not any(r["type"].startswith("aws:") for r in result["resources"])

    def test_existing_detector_does_not_create_another(self) -> None:
        result = record(
            {
                "monitoringEnabled": True,
                "monitoringGuardDutyMode": "existing",
                "monitoringGuardDutyDetectorId": "a" * 32,
            }
        )
        assert "error" not in result
        assert not any(r["type"] == "aws:guardduty/detector:Detector" for r in result["resources"])

    def test_audit_retention_encryption_tls_and_log_integrity(self) -> None:
        resources = self.full["resources"]
        trail = next(r["inputs"] for r in resources if r["type"] == "aws:cloudtrail/trail:Trail")
        assert trail["enableLogFileValidation"]
        assert trail["isMultiRegionTrail"]
        assert trail["eventSelectors"][0]["includeManagementEvents"]
        assert "dataResources" not in trail["eventSelectors"][0]
        bucket_policy = next(r for r in resources if r["type"] == "aws:s3/bucketPolicy:BucketPolicy")
        statements = json.loads(bucket_policy["inputs"]["policy"])["Statement"]
        assert statements[0]["Condition"] == {"Bool": {"aws:SecureTransport": "false"}}
        assert "aws:SourceArn" in statements[2]["Condition"]["StringEquals"]
        encryption = next(
            r
            for r in resources
            if r["type"] == "aws:s3/bucketServerSideEncryptionConfigurationV2:BucketServerSideEncryptionConfigurationV2"
        )
        assert encryption["inputs"]["rules"][0]["applyServerSideEncryptionByDefault"]["sseAlgorithm"] == "AES256"
        assert "eg-monitoring-audit" in self.full["protected"]
        assert "eg-monitoring-guardduty" in self.full["protected"]

    def test_agent_config_is_bounded_and_does_not_ship_application_logs(self) -> None:
        cfg = json.loads((HERE.parent / "monitoring/cloudwatch-agent.json").read_text())
        assert cfg["agent"]["metrics_collection_interval"] == 60
        assert cfg["metrics"]["namespace"] == "Earthgrep/Host"
        files = cfg["logs"]["logs_collected"]["files"]["collect_list"]
        assert [f["file_path"] for f in files] == ["/var/log/earthgrep-monitoring/health.log"]

    def test_optional_guardduty_plans_and_agent_installation_are_disabled(self) -> None:
        features = {
            r["inputs"]["name"]: r["inputs"]
            for r in self.full["resources"]
            if r["type"] == "aws:guardduty/detectorFeature:DetectorFeature"
        }
        assert len(features) == 7
        assert all(feature["status"] == "DISABLED" for feature in features.values())
        additions = {
            option["name"]: option["status"]
            for feature in features.values()
            for option in feature.get("additionalConfigurations", [])
        }
        assert additions == {
            "RDS_DATA_RISK": "DISABLED",
            "EKS_ADDON_MANAGEMENT": "DISABLED",
            "ECS_FARGATE_AGENT_MANAGEMENT": "DISABLED",
            "EC2_AGENT_MANAGEMENT": "DISABLED",
        }

    def test_collector_aws_reads_have_matching_iam_actions(self) -> None:
        source = (HERE.parent / "monitoring/collector/collector.py").read_text()
        methods = {
            node.func.attr
            for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr.startswith(("get_", "list_", "lookup_", "describe_"))
        }
        mapping = {
            "get_cost_and_usage": "ce:GetCostAndUsage",
            "get_detector": "guardduty:GetDetector",
            "get_findings_statistics": "guardduty:GetFindingsStatistics",
            "lookup_events": "cloudtrail:LookupEvents",
            "describe_instances": "ec2:DescribeInstances",
            "describe_instance_types": "ec2:DescribeInstanceTypes",
            "list_metrics": "cloudwatch:ListMetrics",
            "get_metric_data": "cloudwatch:GetMetricData",
        }
        # STS GetCallerIdentity needs no IAM grant; it validates direct temporary-role credentials.
        permission_free = {"get_caller_identity"}
        assert methods <= mapping.keys() | permission_free, "New collector API needs an explicit IAM review"
        policy = next(
            r
            for r in self.enabled["resources"]
            if r["name"] == "eg-monitoring-read" and r["type"] == "aws:iam/rolePolicy:RolePolicy"
        )
        actions = {a for s in json.loads(policy["inputs"]["policy"])["Statement"] for a in s["Action"]}
        assert {mapping[method] for method in methods - permission_free} <= actions


if __name__ == "__main__":
    unittest.main()
