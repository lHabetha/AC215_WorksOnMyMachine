"""Multi-year change store (owner: multi-year thread). Runbook: infra/aws/history/README.md.

A temporary build VM (eg-history-build, started by infra/aws/history/launch.sh, which runs as a job on the data box)
reads the yearly 40 m layers under index/ in the data bucket, writes its results under history/, and terminates
itself. Phase 1 runs the storage test on it; phase 2 the store build. Nothing here creates the VM; Pulumi only holds
its role, its security group and the data box's right to start and stop it. The search box may read history/ (the
store is copied onto its NVMe at boot, like the index).
"""

import json

import pulumi
import pulumi_aws as aws

from common import ACCOUNT, REGION, tags
from iam import profile_data
from network import vpc
from storage import data_bucket, ops_bucket

NAME = "eg-history-build"
VM_TAG = "history-build"  # tag Role on the VM: the data box may only start and terminate instances with it

sg_history_build = aws.ec2.SecurityGroup(
    NAME,
    name=NAME,
    description="Change-store build VM: no inbound (SSM only)",
    vpc_id=vpc.id,
    egress=[aws.ec2.SecurityGroupEgressArgs(protocol="-1", from_port=0, to_port=0, cidr_blocks=["0.0.0.0/0"])],
    tags=tags(NAME),
)

_role = aws.iam.Role(
    NAME,
    name=NAME,
    assume_role_policy=json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [
                {"Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"}, "Action": "sts:AssumeRole"}
            ],
        }
    ),
    tags=tags(NAME),
)
aws.iam.RolePolicyAttachment(
    f"{NAME}-ssm", role=_role.name, policy_arn="arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
)
aws.iam.RolePolicy(
    NAME,
    role=_role.id,
    policy=pulumi.Output.all(data_bucket.bucket, ops_bucket.bucket).apply(
        lambda a: json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Action": "s3:ListBucket",
                        "Resource": f"arn:aws:s3:::{a[0]}",
                        "Condition": {"StringLike": {"s3:prefix": ["index/*", "history/*"]}},
                    },
                    {"Effect": "Allow", "Action": "s3:GetObject", "Resource": f"arn:aws:s3:::{a[0]}/index/*"},
                    {
                        "Effect": "Allow",
                        "Action": ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload"],
                        "Resource": f"arn:aws:s3:::{a[0]}/history/*",
                    },
                    {
                        "Effect": "Allow",
                        "Action": ["s3:PutObject", "s3:AbortMultipartUpload"],
                        "Resource": f"arn:aws:s3:::{a[1]}/logs/history/*",
                    },
                ],
            }
        )
    ),
)
profile_history_build = aws.iam.InstanceProfile(NAME, name=NAME, role=_role.name, tags=tags(NAME))

# --- the data box starts the VM (launch.sh), watches it and terminates it on failure --------------------------------
_ec2 = f"arn:aws:ec2:{REGION}:{ACCOUNT}"
aws.iam.RolePolicy(
    "eg-data-history",
    role=profile_data.role,
    policy=pulumi.Output.all(_role.arn, profile_history_build.arn, data_bucket.bucket).apply(
        lambda a: json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {"Effect": "Allow", "Action": "ec2:Describe*", "Resource": "*"},
                    {"Effect": "Allow", "Action": "iam:PassRole", "Resource": a[0]},
                    {
                        "Effect": "Allow",
                        "Action": "ec2:RunInstances",
                        "Resource": f"{_ec2}:instance/*",
                        "Condition": {
                            "ArnEquals": {"ec2:InstanceProfile": a[1]},
                            "StringEquals": {"aws:RequestTag/Role": VM_TAG},
                        },
                    },
                    {
                        "Effect": "Allow",
                        "Action": "ec2:RunInstances",
                        "Resource": [
                            f"{_ec2}:volume/*",
                            f"{_ec2}:network-interface/*",
                            f"{_ec2}:subnet/*",
                            f"{_ec2}:security-group/*",
                            f"arn:aws:ec2:{REGION}::image/*",
                        ],
                    },
                    {
                        "Effect": "Allow",
                        "Action": "ec2:CreateTags",
                        "Resource": [f"{_ec2}:volume/*", f"{_ec2}:instance/*"],
                        "Condition": {"StringEquals": {"ec2:CreateAction": "RunInstances"}},
                    },
                    {
                        "Effect": "Allow",
                        "Action": "ec2:TerminateInstances",
                        "Resource": f"{_ec2}:instance/*",
                        "Condition": {"StringEquals": {"aws:ResourceTag/Role": VM_TAG}},
                    },
                    {
                        "Effect": "Allow",
                        "Action": "s3:ListBucket",
                        "Resource": f"arn:aws:s3:::{a[2]}",
                        "Condition": {"StringLike": {"s3:prefix": ["history/*"]}},
                    },
                    {
                        "Effect": "Allow",
                        "Action": ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload"],
                        "Resource": f"arn:aws:s3:::{a[2]}/history/*",
                    },
                ],
            }
        )
    ),
)

pulumi.export("sg_history_build", sg_history_build.id)
pulumi.export("profile_history_build", profile_history_build.name)
