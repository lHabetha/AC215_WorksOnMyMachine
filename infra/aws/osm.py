"""OpenStreetMap for all 43 countries (owner: OSM thread). Runbook and design: infra/aws/osm/README.md.

A temporary import VM (eg-osm-build, started by infra/aws/osm/rebuild.sh, which runs as a job on the data box) imports
the Geofabrik extracts with osm2pgsql into a fresh EBS volume, then terminates. The data box mounts that volume at
/osm and serves it as a second Postgres (eg-osm-pg, PostgreSQL 18 + PostGIS 3.6) on port 5433, next to the app's
Postgres on 5432. A rebuild swaps the volume. Nothing here creates the VM or the volume; Pulumi only holds the
roles, the security group, the reader password and the port rule.
"""

import importlib.util
import json

import pulumi
import pulumi_aws as aws

from boxes import generated_secret
from common import ACCOUNT, REGION, tags
from iam import profile_data
from network import sg_app, sg_data, vpc
from storage import data_bucket, ops_bucket

OSM_PORT = 5433
osm_reader_password = generated_secret("OSM_READER_PASSWORD")

# --- the import VM: no inbound, egress for Geofabrik/Docker Hub -----------------------------------------------------
sg_osm_build = aws.ec2.SecurityGroup(
    "eg-osm-build",
    name="eg-osm-build",
    description="OSM import VM: no inbound (SSM only)",
    vpc_id=vpc.id,
    egress=[aws.ec2.SecurityGroupEgressArgs(protocol="-1", from_port=0, to_port=0, cidr_blocks=["0.0.0.0/0"])],
    tags=tags("eg-osm-build"),
)

aws.vpc.SecurityGroupIngressRule(
    "data-5433-from-app",
    security_group_id=sg_data.id,
    referenced_security_group_id=sg_app.id,
    ip_protocol="tcp",
    from_port=OSM_PORT,
    to_port=OSM_PORT,
    tags=tags("data-5433-from-app"),
)

_build_role = aws.iam.Role(
    "eg-osm-build",
    name="eg-osm-build",
    assume_role_policy=json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [
                {"Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"}, "Action": "sts:AssumeRole"}
            ],
        }
    ),
    tags=tags("eg-osm-build"),
)
aws.iam.RolePolicyAttachment(
    "eg-osm-build-ssm", role=_build_role.name, policy_arn="arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
)
aws.iam.RolePolicy(
    "eg-osm-build",
    role=_build_role.id,
    policy=pulumi.Output.all(data_bucket.bucket, ops_bucket.bucket, osm_reader_password.arn).apply(
        lambda a: json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Action": "s3:ListBucket",
                        "Resource": f"arn:aws:s3:::{a[0]}",
                        "Condition": {"StringLike": {"s3:prefix": ["osm/*"]}},
                    },
                    {
                        "Effect": "Allow",
                        "Action": ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload"],
                        "Resource": f"arn:aws:s3:::{a[0]}/osm/*",
                    },
                    {
                        "Effect": "Allow",
                        "Action": ["s3:PutObject", "s3:AbortMultipartUpload"],
                        "Resource": f"arn:aws:s3:::{a[1]}/logs/osm/*",
                    },
                    {"Effect": "Allow", "Action": "secretsmanager:GetSecretValue", "Resource": a[2]},
                ],
            }
        )
    ),
)
profile_osm_build = aws.iam.InstanceProfile(
    "eg-osm-build", name="eg-osm-build", role=_build_role.name, tags=tags("eg-osm-build")
)

# --- the data box runs the rebuild: start the import VM, create and swap the OSM volume ----------------------------
_ec2 = f"arn:aws:ec2:{REGION}:{ACCOUNT}"
aws.iam.RolePolicy(
    "eg-data-osm",
    role=profile_data.role,
    policy=pulumi.Output.all(_build_role.arn, profile_osm_build.arn, data_bucket.bucket, osm_reader_password.arn).apply(
        lambda a: json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {"Effect": "Allow", "Action": "ec2:Describe*", "Resource": "*"},
                    {"Effect": "Allow", "Action": "iam:PassRole", "Resource": a[0]},
                    # The import VM: only with the build profile and the tag Role=osm-build.
                    {
                        "Effect": "Allow",
                        "Action": "ec2:RunInstances",
                        "Resource": f"{_ec2}:instance/*",
                        "Condition": {
                            "ArnEquals": {"ec2:InstanceProfile": a[1]},
                            "StringEquals": {"aws:RequestTag/Role": "osm-build"},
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
                        "Action": "ec2:TerminateInstances",
                        "Resource": f"{_ec2}:instance/*",
                        "Condition": {"StringEquals": {"aws:ResourceTag/Role": "osm-build"}},
                    },
                    # OSM volumes: created with Role=osm, and only those are attached, changed or deleted.
                    {
                        "Effect": "Allow",
                        "Action": "ec2:CreateVolume",
                        "Resource": f"{_ec2}:volume/*",
                        "Condition": {"StringEquals": {"aws:RequestTag/Role": "osm"}},
                    },
                    {
                        "Effect": "Allow",
                        "Action": "ec2:CreateTags",
                        "Resource": [f"{_ec2}:volume/*", f"{_ec2}:instance/*"],
                        "Condition": {"StringEquals": {"ec2:CreateAction": ["CreateVolume", "RunInstances"]}},
                    },
                    {
                        "Effect": "Allow",
                        "Action": ["ec2:CreateTags", "ec2:DeleteTags"],
                        "Resource": f"{_ec2}:volume/*",
                        "Condition": {"StringEquals": {"aws:ResourceTag/Role": "osm"}},
                    },
                    {
                        "Effect": "Allow",
                        "Action": [
                            "ec2:AttachVolume",
                            "ec2:DetachVolume",
                            "ec2:DeleteVolume",
                            "ec2:ModifyVolume",
                        ],
                        "Resource": f"{_ec2}:volume/*",
                        "Condition": {"StringEquals": {"aws:ResourceTag/Role": "osm"}},
                    },
                    {
                        "Effect": "Allow",
                        "Action": ["ec2:AttachVolume", "ec2:DetachVolume"],
                        "Resource": f"{_ec2}:instance/*",
                        "Condition": {"StringEquals": {"aws:ResourceTag/Name": ["eg-data", "eg-osm-build"]}},
                    },
                    {
                        "Effect": "Allow",
                        "Action": "s3:ListBucket",
                        "Resource": f"arn:aws:s3:::{a[2]}",
                        "Condition": {"StringLike": {"s3:prefix": ["osm/*"]}},
                    },
                    {
                        # Delete: osm-rebuild.sh keeps the merged extracts of the newest two builds only.
                        "Effect": "Allow",
                        "Action": ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload", "s3:DeleteObject"],
                        "Resource": f"arn:aws:s3:::{a[2]}/osm/*",
                    },
                    {"Effect": "Allow", "Action": "secretsmanager:GetSecretValue", "Resource": a[3]},
                ],
            }
        )
    ),
)

# --- Anthony's research VM: read-only, as osm_reader (his login may not read earthgrep/* secrets; the VM's role may
# read this one) --------------------------------------------------------------------------------------------------
if importlib.util.find_spec("research"):
    from research import role as research_role
    from research import sg_research

    aws.vpc.SecurityGroupIngressRule(
        "data-5433-from-research",
        security_group_id=sg_data.id,
        referenced_security_group_id=sg_research.id,
        ip_protocol="tcp",
        from_port=OSM_PORT,
        to_port=OSM_PORT,
        tags=tags("data-5433-from-research"),
    )
    aws.iam.RolePolicy(
        "eg-research-osm",
        role=research_role.id,
        policy=osm_reader_password.arn.apply(
            lambda arn: json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [{"Effect": "Allow", "Action": "secretsmanager:GetSecretValue", "Resource": arn}],
                }
            )
        ),
    )

pulumi.export("sg_osm_build", sg_osm_build.id)
pulumi.export("profile_osm_build", profile_osm_build.name)
