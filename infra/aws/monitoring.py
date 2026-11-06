"""Optional monitoring resources; importing with monitoringEnabled unset creates nothing.

No boot script or existing instance is modified. Enable only after live inventory and a
full-stack preview. See monitoring/infra-README.md for adoption and cost controls.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pulumi
import pulumi_aws as aws

NAMESPACE = "Earthgrep/Host"
LOG_GROUP = "/earthgrep/monitoring/health"
ROLE_NAME = "eg-monitoring-read"
AGENT_PARAMETER = "AmazonCloudWatch-earthgrep"  # the agent's own policy may read SSM parameters AmazonCloudWatch-*
AGENT_POLICY = "arn:aws:iam::aws:policy/CloudWatchAgentServerPolicy"
HERE = Path(__file__).resolve().parent
GRAFANA_PORT = 3300  # compose.production.yml; the tunnel route to ops.earthgrep.com points at DATA_IP:3300


@dataclass(frozen=True)
class Options:
    """Explicit opt-ins keep existing production resources outside this change."""

    instances: dict[str, str]
    retention: int = 14
    guardduty_mode: str = "off"
    detector_id: str | None = None
    create_trail: bool = False
    emails: tuple[str, ...] = ()
    access_route: bool = False
    fleet_agent: bool = False
    agent_roles: tuple[str, ...] = ()

    @classmethod
    def from_config(cls, config: pulumi.Config) -> Options:
        instances = config.get_object("monitoringInstances") or {}
        if not isinstance(instances, dict) or len(instances) > 8:
            raise ValueError("monitoringInstances must map at most eight box names to EC2 instance IDs")
        for name, instance in instances.items():
            if not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", name) or not re.fullmatch(r"i-[0-9a-f]{8,17}", instance):
                raise ValueError("monitoringInstances has an invalid box name or EC2 instance ID")
        if len(set(instances.values())) != len(instances):
            raise ValueError("monitoringInstances must not repeat instance IDs")
        retention = config.get_int("monitoringLogRetentionDays") or 14
        if retention not in (7, 14, 30):
            raise ValueError("monitoringLogRetentionDays must be 7, 14, or 30")
        mode = config.get("monitoringGuardDutyMode") or "off"
        detector = config.get("monitoringGuardDutyDetectorId")
        if mode not in ("off", "existing", "create"):
            raise ValueError("monitoringGuardDutyMode must be off, existing, or create")
        if mode == "existing" and (not detector or not re.fullmatch(r"[0-9a-f]{32}", detector)):
            raise ValueError("existing GuardDuty mode requires a 32-character detector ID")
        if mode != "existing" and detector:
            raise ValueError("monitoringGuardDutyDetectorId is only valid with existing mode")
        if mode == "create" and not config.get_bool("monitoringNoExistingDetectorConfirmed"):
            raise ValueError("Inventory GuardDuty first; set monitoringNoExistingDetectorConfirmed only if absent")
        create_trail = config.get_bool("monitoringCreateTrail") or False
        if create_trail and not config.get_bool("monitoringNoExistingTrailConfirmed"):
            raise ValueError(
                "Inventory trails first; set monitoringNoExistingTrailConfirmed only if a new one is needed"
            )
        emails = config.get_object("monitoringAlertEmails") or []
        if not isinstance(emails, list) or len(emails) > 5:
            raise ValueError("monitoringAlertEmails must be an explicit list of at most five approved recipients")
        if any(not isinstance(e, str) or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", e) for e in emails):
            raise ValueError("monitoringAlertEmails contains an invalid address")
        access_route = config.get_bool("monitoringAccessRoute") or False
        fleet_agent = config.get_bool("monitoringFleetAgent") or False
        roles = config.get_object("monitoringAgentRoles") or []
        if not isinstance(roles, list) or any(
            not isinstance(r, str) or not re.fullmatch(r"eg-[a-z0-9-]{1,40}", r) for r in roles
        ):
            raise ValueError("monitoringAgentRoles must list Earthgrep instance role names (eg-...)")
        return cls(
            instances,
            retention,
            mode,
            detector,
            create_trail,
            tuple(dict.fromkeys(emails)),
            access_route,
            fleet_agent,
            tuple(dict.fromkeys(roles)),
        )


def read_policy(account: str, region: str, detector_id: str | None = None) -> dict[str, Any]:
    """No secrets, S3 object bodies, IAM credentials, or application writes are readable."""
    detector = detector_id or "*"
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "MetricsAndInventory",
                "Effect": "Allow",
                "Action": [
                    "cloudwatch:GetMetricData",
                    "cloudwatch:GetMetricStatistics",
                    "cloudwatch:ListMetrics",
                    "cloudwatch:DescribeAlarms",
                    "ec2:DescribeInstances",
                    "ec2:DescribeInstanceTypes",
                    "ec2:DescribeRegions",
                    "ec2:DescribeTags",
                ],
                "Resource": "*",  # These APIs do not support resource-level permissions.
                "Condition": {"StringEquals": {"aws:RequestedRegion": region}},
            },
            {
                "Sid": "HealthLogsOnly",
                "Effect": "Allow",
                "Action": ["logs:DescribeLogStreams", "logs:GetLogEvents", "logs:FilterLogEvents"],
                "Resource": f"arn:aws:logs:{region}:{account}:log-group:{LOG_GROUP}:*",
            },
            {
                "Sid": "CostAndBudgetRead",
                "Effect": "Allow",
                "Action": ["ce:GetCostAndUsage", "budgets:ViewBudget"],
                "Resource": "*",  # Billing is global; collector must cache CE results for >= 6 hours.
            },
            {
                "Sid": "SecurityDiscovery",
                "Effect": "Allow",
                "Action": ["guardduty:ListDetectors", "cloudtrail:LookupEvents", "cloudtrail:DescribeTrails"],
                "Resource": "*",
                "Condition": {"StringEquals": {"aws:RequestedRegion": region}},
            },
            {
                "Sid": "DetectorRead",
                "Effect": "Allow",
                "Action": ["guardduty:GetDetector", "guardduty:ListFindings", "guardduty:GetFindingsStatistics"],
                "Resource": f"arn:aws:guardduty:{region}:{account}:detector/{detector}",
            },
            {
                "Sid": "TrailStatus",
                "Effect": "Allow",
                "Action": ["cloudtrail:GetTrailStatus"],
                "Resource": f"arn:aws:cloudtrail:*:{account}:trail/*",
            },
        ],
    }


def _security_group_id(name: str) -> str:
    """Look up one of the main stack's groups by name; never manage the group itself from this project."""
    return aws.ec2.get_security_group(
        filters=[
            aws.ec2.GetSecurityGroupFilterArgs(name="group-name", values=[name]),
            aws.ec2.GetSecurityGroupFilterArgs(name="tag:Project", values=["earthgrep"]),
        ]
    ).id


def _create_access_route(labels: dict[str, str]) -> None:
    """Grafana on the data box, reachable only from the App VMs, whose cloudflared serves ops.earthgrep.com.

    The main stack keeps every ingress rule as its own resource (network.py), so this additional standalone rule
    does not fight it. Cloudflare Access in front and Grafana's JWT check behind it do the authentication.
    """
    aws.vpc.SecurityGroupIngressRule(
        "data-3300-from-app",
        security_group_id=_security_group_id("eg-data"),
        referenced_security_group_id=_security_group_id("eg-app"),
        ip_protocol="tcp",
        from_port=GRAFANA_PORT,
        to_port=GRAFANA_PORT,
        description="Grafana for ops.earthgrep.com via the Cloudflare tunnel on the App VMs",
        tags={**labels, "Name": "data-3300-from-app"},
    )


def _create_fleet_agent(roles: tuple[str, ...], labels: dict[str, str]) -> None:
    """CloudWatch agent (RAM and disk) on every VM tagged Project=earthgrep, including VMs launched later.

    State Manager runs monitoring/fleet-agent.sh on each matching instance when it registers and then daily; it
    installs the agent if missing and loads the config from one SSM parameter. Core roles already carry
    CloudWatchAgentServerPolicy (iam.py); the other instance roles get it as an additional attachment, which the
    main stack (separate RolePolicyAttachment resources, no exclusive policy lists) leaves alone.
    """
    config = json.loads((HERE / "monitoring/cloudwatch-agent.json").read_text())
    parameter = aws.ssm.Parameter(
        "eg-cloudwatch-agent-config",
        name=AGENT_PARAMETER,
        type="String",
        tier="Standard",
        insecure_value=json.dumps(config, separators=(",", ":")),  # not a secret: readable diffs
        description="CloudWatch agent config for Earthgrep VMs (infra/aws/monitoring/cloudwatch-agent.json)",
        tags=labels,
    )
    attachments = [
        aws.iam.RolePolicyAttachment(f"{role}-cloudwatch-agent", role=role, policy_arn=AGENT_POLICY) for role in roles
    ]
    aws.ssm.Association(
        "eg-cloudwatch-agent",
        association_name="eg-cloudwatch-agent",
        name="AWS-RunShellScript",
        targets=[aws.ssm.AssociationTargetArgs(key="tag:Project", values=["earthgrep"])],
        parameters={"commands": (HERE / "monitoring/fleet-agent.sh").read_text(), "executionTimeout": "900"},
        schedule_expression="rate(1 day)",
        max_concurrency="1",  # one VM at a time
        max_errors="100%",  # one VM failing must not stop the others
        opts=pulumi.ResourceOptions(depends_on=[parameter, *attachments]),
    )


def create_resources(options: Options, account: str, region: str) -> None:
    """Register resources only; callers must opt in."""
    labels = {"Project": "earthgrep", "Stack": pulumi.get_stack(), "ManagedBy": "pulumi"}
    if options.access_route:
        _create_access_route(labels)
    if options.fleet_agent:
        _create_fleet_agent(options.agent_roles, labels)
    data_role_arn = f"arn:aws:iam::{account}:role/eg-data"
    monitoring_role = aws.iam.Role(
        "eg-monitoring-read",
        name=ROLE_NAME,
        tags=labels,
        assume_role_policy=json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [{"Effect": "Allow", "Principal": {"AWS": data_role_arn}, "Action": "sts:AssumeRole"}],
            }
        ),
    )
    aws.iam.RolePolicy(
        "eg-monitoring-read",
        role=monitoring_role.id,
        policy=json.dumps(read_policy(account, region, options.detector_id)),
    )
    # Additive named policy; never replace the data box's existing policy or profile.
    aws.iam.RolePolicy(
        "eg-data-assume-monitoring",
        role="eg-data",
        policy=monitoring_role.arn.apply(
            lambda arn: json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Action": "sts:AssumeRole",
                            "Resource": arn,
                        }
                    ],
                }
            )
        ),
    )
    logs = aws.cloudwatch.LogGroup(
        "eg-monitoring-health", name=LOG_GROUP, retention_in_days=options.retention, tags=labels
    )
    # A customer-managed key permits EventBridge and CloudWatch to publish to encrypted SNS.
    # https://docs.aws.amazon.com/sns/latest/dg/sns-key-management.html
    key = aws.kms.Key(
        "eg-monitoring-alerts",
        enable_key_rotation=True,
        deletion_window_in_days=30,
        description="Earthgrep monitoring alerts",
        tags=labels,
        policy=json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Sid": "AccountAdministration",
                        "Effect": "Allow",
                        "Principal": {"AWS": f"arn:aws:iam::{account}:root"},
                        "Action": "kms:*",
                        "Resource": "*",
                    },
                    {
                        "Sid": "MonitoringPublishers",
                        "Effect": "Allow",
                        "Principal": {"Service": "cloudwatch.amazonaws.com"},
                        "Action": ["kms:GenerateDataKey*", "kms:Decrypt"],
                        "Resource": "*",
                        "Condition": {
                            "StringEquals": {"aws:SourceAccount": account},
                            "ArnLike": {
                                "aws:SourceArn": f"arn:aws:cloudwatch:{region}:{account}:alarm:eg-monitoring-*"
                            },
                        },
                    },
                ],
            }
        ),
        opts=pulumi.ResourceOptions(protect=True),
    )
    topic = aws.sns.Topic("eg-monitoring-alerts", name="eg-monitoring-alerts", kms_master_key_id=key.arn, tags=labels)
    rule = aws.cloudwatch.EventRule(
        "eg-monitoring-guardduty",
        description="Medium/high GuardDuty findings (no raw finding in SNS)",
        event_pattern=json.dumps(
            {
                "source": ["aws.guardduty"],
                "detail-type": ["GuardDuty Finding"],
                "account": [account],
                "region": [region],
                "detail": {"severity": [{"numeric": [">=", 4]}]},
            }
        ),
        tags=labels,
    )
    # An execution role avoids the restrictions on conditions for EventBridge's
    # direct service-principal SNS/KMS policies. Its trust is restricted to this rule.
    # https://docs.aws.amazon.com/eventbridge/latest/userguide/eb-use-resource-based.html
    event_role = aws.iam.Role(
        "eg-monitoring-events",
        tags=labels,
        assume_role_policy=rule.arn.apply(
            lambda arn: json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Principal": {"Service": "events.amazonaws.com"},
                            "Action": "sts:AssumeRole",
                            "Condition": {
                                "StringEquals": {"aws:SourceAccount": account},
                                "ArnEquals": {"aws:SourceArn": arn},
                            },
                        }
                    ],
                }
            )
        ),
    )
    event_policy = aws.iam.RolePolicy(
        "eg-monitoring-events",
        role=event_role.id,
        policy=pulumi.Output.all(topic.arn, key.arn).apply(
            lambda values: json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {"Effect": "Allow", "Action": "sns:Publish", "Resource": values[0]},
                        {"Effect": "Allow", "Action": ["kms:GenerateDataKey*", "kms:Decrypt"], "Resource": values[1]},
                    ],
                }
            )
        ),
    )
    topic_policy = aws.sns.TopicPolicy(
        "eg-monitoring-alerts",
        arn=topic.arn,
        policy=topic.arn.apply(
            lambda arn: json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Sid": "AlarmPublish",
                            "Effect": "Allow",
                            "Principal": {"Service": "cloudwatch.amazonaws.com"},
                            "Action": "sns:Publish",
                            "Resource": arn,
                            "Condition": {
                                "StringEquals": {"aws:SourceAccount": account},
                                "ArnLike": {
                                    "aws:SourceArn": f"arn:aws:cloudwatch:{region}:{account}:alarm:eg-monitoring-*"
                                },
                            },
                        },
                    ],
                }
            )
        ),
    )
    aws.cloudwatch.EventTarget(
        "eg-monitoring-guardduty",
        rule=rule.name,
        arn=topic.arn,
        role_arn=event_role.arn,
        input_transformer=aws.cloudwatch.EventTargetInputTransformerArgs(
            input_paths={"id": "$.detail.id", "severity": "$.detail.severity", "region": "$.region"},
            input_template='"GuardDuty finding <id>, severity <severity>, region <region>. Review AWS console."',
        ),
        opts=pulumi.ResourceOptions(depends_on=[topic_policy, event_policy]),
    )
    for index, email in enumerate(options.emails):
        aws.sns.TopicSubscription(f"eg-monitoring-email-{index}", topic=topic.arn, protocol="email", endpoint=email)
    for name, instance_id in options.instances.items():
        for suffix, namespace, metric, threshold, period, count in (
            ("cpu", "AWS/EC2", "CPUUtilization", 90, 300, 3),
            ("status", "AWS/EC2", "StatusCheckFailed", 0, 300, 2),
            ("memory", NAMESPACE, "mem_used_percent", 90, 60, 5),
        ):
            aws.cloudwatch.MetricAlarm(
                f"eg-monitoring-{name}-{suffix}",
                name=f"eg-monitoring-{name}-{suffix}",
                namespace=namespace,
                metric_name=metric,
                dimensions={"InstanceId": instance_id},
                comparison_operator="GreaterThanThreshold",
                threshold=threshold,
                evaluation_periods=count,
                datapoints_to_alarm=count,
                period=period,
                statistic="Maximum" if suffix == "status" else "Average",
                treat_missing_data="missing",
                alarm_actions=[topic.arn],
                ok_actions=[topic.arn],
                insufficient_data_actions=[topic.arn],
                tags=labels,
            )
    detector_id: pulumi.Input[str] | None = options.detector_id
    if options.guardduty_mode == "create":
        detector = aws.guardduty.Detector(
            "eg-monitoring-guardduty",
            enable=True,
            finding_publishing_frequency="FIFTEEN_MINUTES",
            tags=labels,
            opts=pulumi.ResourceOptions(protect=True),
        )
        # AWS enables some new-detector plans by default. Explicitly disable the extra
        # paid protection plans; changes to these need separate cost/security review.
        disabled_additions = {
            "RDS_LOGIN_EVENTS": ("RDS_DATA_RISK",),
            "EKS_RUNTIME_MONITORING": ("EKS_ADDON_MANAGEMENT",),
            "RUNTIME_MONITORING": (
                "EKS_ADDON_MANAGEMENT",
                "ECS_FARGATE_AGENT_MANAGEMENT",
                "EC2_AGENT_MANAGEMENT",
            ),
        }
        for feature in (
            "S3_DATA_EVENTS",
            "EKS_AUDIT_LOGS",
            "EBS_MALWARE_PROTECTION",
            "RDS_LOGIN_EVENTS",
            "LAMBDA_NETWORK_LOGS",
            "EKS_RUNTIME_MONITORING",
            "RUNTIME_MONITORING",
        ):
            aws.guardduty.DetectorFeature(
                f"eg-monitoring-{feature.lower().replace('_', '-')}",
                detector_id=detector.id,
                name=feature,
                status="DISABLED",
                additional_configurations=[
                    {"name": name, "status": "DISABLED"} for name in disabled_additions.get(feature, ())
                ]
                or None,
            )
        detector_id = detector.id
    if options.create_trail:
        _create_trail(account, region, labels)
    pulumi.export("monitoring_read_role_arn", monitoring_role.arn)
    pulumi.export("monitoring_alert_topic_arn", topic.arn)
    pulumi.export("monitoring_log_group_name", logs.name)
    pulumi.export("monitoring_guardduty_detector_id", detector_id)


def _create_trail(account: str, region: str, labels: dict[str, str]) -> None:
    """Separate management-event trail; never adopts or modifies an existing trail."""
    trail_name = "eg-monitoring-audit"
    trail_arn = f"arn:aws:cloudtrail:{region}:{account}:trail/{trail_name}"
    bucket_name = f"earthgrep-audit-{account}-{region}"
    bucket = aws.s3.BucketV2(
        "eg-monitoring-audit", bucket=bucket_name, tags=labels, opts=pulumi.ResourceOptions(protect=True)
    )
    public = aws.s3.BucketPublicAccessBlock(
        "eg-monitoring-audit",
        bucket=bucket.id,
        block_public_acls=True,
        block_public_policy=True,
        ignore_public_acls=True,
        restrict_public_buckets=True,
    )
    encryption = aws.s3.BucketServerSideEncryptionConfigurationV2(
        "eg-monitoring-audit",
        bucket=bucket.id,
        rules=[{"apply_server_side_encryption_by_default": {"sse_algorithm": "AES256"}}],
    )
    versioning = aws.s3.BucketVersioningV2(
        "eg-monitoring-audit", bucket=bucket.id, versioning_configuration={"status": "Enabled"}
    )
    aws.s3.BucketLifecycleConfigurationV2(
        "eg-monitoring-audit",
        bucket=bucket.id,
        rules=[
            {
                "id": "audit-90-days",
                "status": "Enabled",
                "filter": {"prefix": ""},
                "expiration": {"days": 90},
                "noncurrent_version_expiration": {"noncurrent_days": 30},
                "abort_incomplete_multipart_upload": {"days_after_initiation": 1},
            }
        ],
        opts=pulumi.ResourceOptions(depends_on=[versioning]),
    )
    policy = aws.s3.BucketPolicy(
        "eg-monitoring-audit",
        bucket=bucket.id,
        policy=json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Sid": "TLSOnly",
                        "Effect": "Deny",
                        "Principal": "*",
                        "Action": "s3:*",
                        "Resource": [f"arn:aws:s3:::{bucket_name}", f"arn:aws:s3:::{bucket_name}/*"],
                        "Condition": {"Bool": {"aws:SecureTransport": "false"}},
                    },
                    {
                        "Sid": "CloudTrailAcl",
                        "Effect": "Allow",
                        "Principal": {"Service": "cloudtrail.amazonaws.com"},
                        "Action": "s3:GetBucketAcl",
                        "Resource": f"arn:aws:s3:::{bucket_name}",
                        "Condition": {"StringEquals": {"aws:SourceArn": trail_arn}},
                    },
                    {
                        "Sid": "CloudTrailWrite",
                        "Effect": "Allow",
                        "Principal": {"Service": "cloudtrail.amazonaws.com"},
                        "Action": "s3:PutObject",
                        "Resource": f"arn:aws:s3:::{bucket_name}/AWSLogs/{account}/*",
                        "Condition": {
                            "StringEquals": {"aws:SourceArn": trail_arn, "s3:x-amz-acl": "bucket-owner-full-control"}
                        },
                    },
                ],
            }
        ),
    )
    trail = aws.cloudtrail.Trail(
        "eg-monitoring-audit",
        name=trail_name,
        s3_bucket_name=bucket.bucket,
        is_multi_region_trail=True,
        include_global_service_events=True,
        enable_log_file_validation=True,
        enable_logging=True,
        event_selectors=[{"include_management_events": True, "read_write_type": "All"}],
        tags=labels,
        opts=pulumi.ResourceOptions(protect=True, depends_on=[policy, public, encryption]),
    )
    pulumi.export("monitoring_trail_arn", trail.arn)


_config = pulumi.Config()
if _config.get_bool("monitoringEnabled"):
    # Validate before registering anything. No AWS invokes at all in the default-disabled path.
    _options = Options.from_config(_config)
    _identity = aws.get_caller_identity()
    _region = aws.get_region().region
    if _identity.account_id != "094028239533" or _region != "us-west-2":
        raise ValueError("Monitoring is scoped to Earthgrep account 094028239533 in us-west-2")
    create_resources(_options, _identity.account_id, _region)
