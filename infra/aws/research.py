"""Research VM for Anthony (owner: research thread): eg-research-anthony, r7i.2xlarge (8 vCPU, 64 GB) + 300 GB gp3,
Ubuntu 24.04, for his year-over-year change-detection tests. Runbook for him: infra/aws/research/README.md.

No inbound rule and no SSH key: shell and VS Code go through SSM Session Manager (SSH over SSM with a one-minute key
pushed by EC2 Instance Connect). The instance role reads the whole data bucket and writes only research/ in it.
research/idle-stop.sh stops the VM after 12 h without work (no CPU load, no network traffic).

His login: an Identity Center user (us-east-1) with an Account Access entitlement to the role eg-research-user:
PowerUserAccess (every service except logins, billing and the organisation) plus passing the research role to VMs he
starts himself, minus the core infrastructure: no network changes, the Pulumi-managed boxes, buckets, secrets and
keys are read-only, and production secrets, database dumps and the Pulumi state are not readable at all.
The user is only created once config `anthonyEmail` is set (Pulumi.prod.yaml).
"""

import json
from pathlib import Path

import pulumi
import pulumi_aws as aws

from common import ACCOUNT, AZ, REGION, tags
from network import subnet, vpc
from storage import data_bucket

NAME = "eg-research-anthony"
INSTANCE_TYPE = "r7i.2xlarge"  # 8 vCPU, 64 GB: one region (NL ~26 M cells/year at 40 m) for all 9 years in RAM
ROOT_GB = 300
IDLE_HOURS = 12  # Linus, 27 Oct 2026
SSO_REGION = "us-east-1"  # where the Identity Center instance lives

config = pulumi.Config()

# --- the VM's role: read the data bucket, write research/ ---------------------------------------------------------
role = aws.iam.Role(
    "eg-research",
    name="eg-research",
    assume_role_policy=json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [
                {"Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"}, "Action": "sts:AssumeRole"}
            ],
        }
    ),
    tags=tags("eg-research"),
)
aws.iam.RolePolicyAttachment(
    "eg-research-ssm", role=role.name, policy_arn="arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
)
aws.iam.RolePolicy(
    "eg-research",
    role=role.id,
    policy=data_bucket.arn.apply(
        lambda arn: json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {"Effect": "Allow", "Action": ["s3:ListBucket", "s3:GetBucketLocation"], "Resource": arn},
                    {"Effect": "Allow", "Action": ["s3:GetObject", "s3:GetObjectTagging"], "Resource": f"{arn}/*"},
                    {
                        "Effect": "Allow",
                        "Action": ["s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload"],
                        "Resource": f"{arn}/research/*",
                    },
                ],
            }
        )
    ),
)
profile = aws.iam.InstanceProfile("eg-research", name="eg-research", role=role.name, tags=tags("eg-research"))

# The guide for coding agents on the VM (eg-fetch.service copies it to ~/AGENTS.md and ~/CLAUDE.md at every boot).
aws.s3.BucketObjectv2(
    "research-agents-md",
    bucket=data_bucket.id,
    key="research/AGENTS.md",
    source=pulumi.FileAsset(str(Path(__file__).parent / "research" / "AGENTS.md")),
    content_type="text/markdown",
    tags=tags("research-agents-md"),
)

# --- the VM -------------------------------------------------------------------------------------------------------
sg_research = aws.ec2.SecurityGroup(
    "eg-research",
    name="eg-research",
    description="Research VMs: no inbound (SSM Session Manager only)",
    vpc_id=vpc.id,
    egress=[aws.ec2.SecurityGroupEgressArgs(protocol="-1", from_port=0, to_port=0, cidr_blocks=["0.0.0.0/0"])],
    tags=tags("eg-research"),
)

# Ubuntu 24.04 LTS, pinned after the first create (ignore_changes below) as for the App VMs.
ami = aws.ssm.get_parameter(name="/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id")

HERE = Path(__file__).parent / "research"
user_data = data_bucket.bucket.apply(
    lambda b: (
        (HERE / "user-data.sh")
        .read_text()
        .replace("@AWS_REGION@", REGION)
        .replace("@DATA_BUCKET@", b)
        .replace("@IDLE_HOURS@", str(IDLE_HOURS))
        .replace("@FETCH_SH@", (HERE / "fetch.sh").read_text())
        .replace("@IDLE_STOP_SH@", (HERE / "idle-stop.sh").read_text())
    )
)

# The VM was removed on Linus's decision (Dec 2026 AWS cost cut: "we don't need them anymore"). Its role, security group
# and Anthony's login stay (osm.py uses the role and group); set KEEP_VM = True to create a fresh VM again.
KEEP_VM = False
if KEEP_VM:
    vm = aws.ec2.Instance(
        NAME,
        ami=ami.value,
        instance_type=INSTANCE_TYPE,
        availability_zone=AZ,
        subnet_id=subnet.id,
        vpc_security_group_ids=[sg_research.id],
        iam_instance_profile=profile.name,
        user_data=user_data,
        user_data_replace_on_change=False,
        instance_initiated_shutdown_behavior="stop",  # idle-stop.sh shuts down = stop (disk and data kept)
        root_block_device=aws.ec2.InstanceRootBlockDeviceArgs(
            volume_type="gp3",
            volume_size=ROOT_GB,
            throughput=250,  # MB/s (gp3 default 125): eg-fetch writes all 9 years of Germany (~145 GB) in ~10 min
            encrypted=True,
            delete_on_termination=True,
            tags=tags(NAME, Owner="anthony"),
        ),
        metadata_options=aws.ec2.InstanceMetadataOptionsArgs(
            http_tokens="required", http_put_response_hop_limit=2, http_endpoint="enabled"
        ),
        disable_api_termination=True,
        tags=tags(NAME, Role="earthgrep-research", Owner="anthony"),
        # instanceType: Anthony may resize his VM himself (stop, change type, start); Pulumi does not undo it.
        opts=pulumi.ResourceOptions(ignore_changes=["ami", "userData", "instanceType"]),
    )

# --- his login: Identity Center user + account access (us-east-1) -------------------------------------------------
# The Identity Center instance has permission sets turned off: like Linus (role managed/AccountFullAccessRole), he
# reaches the account through an Account Access entitlement that maps his user to an IAM role, eg-research-user.
sso = aws.ssoadmin.get_instances(region=SSO_REGION)
SSO_ARN, IDENTITY_STORE = sso.arns[0], sso.identity_store_ids[0]
access_app = aws.accountaccess.get_application(identity_center_instance_arn=SSO_ARN, region=SSO_REGION)

# The core infrastructure (Pulumi-managed boxes, network, buckets, keys) is off limits: it is read-only for him.
_CORE = {"aws:ResourceTag/ManagedBy": "pulumi"}
_NETWORK = [
    *(f"ec2:{verb}{thing}" for verb in ("Create", "Delete") for thing in ("Vpc", "Subnet", "RouteTable", "Route")),
    *("ec2:CreateInternetGateway", "ec2:DeleteInternetGateway", "ec2:AttachInternetGateway"),
    *("ec2:DetachInternetGateway", "ec2:ReplaceRoute", "ec2:AssociateRouteTable", "ec2:DisassociateRouteTable"),
    *("ec2:ModifyVpc*", "ec2:ModifySubnetAttribute", "ec2:CreateVpcEndpoint", "ec2:DeleteVpcEndpoints"),
    *("ec2:CreateNetworkAcl*", "ec2:DeleteNetworkAcl*", "ec2:ReplaceNetworkAcl*"),
    *("ec2:CreateSecurityGroup", "ec2:DeleteSecurityGroup", "ec2:AuthorizeSecurityGroup*"),
    *("ec2:RevokeSecurityGroup*", "ec2:ModifySecurityGroupRules"),
]
_BOX_CHANGES = [
    *("ec2:StopInstances", "ec2:StartInstances", "ec2:RebootInstances", "ec2:TerminateInstances"),
    *("ec2:ModifyInstance*", "ec2:AssociateIamInstanceProfile", "ec2:ReplaceIamInstanceProfileAssociation"),
    *("ec2:AttachVolume", "ec2:DetachVolume", "ec2:DeleteVolume", "ec2:ModifyVolume", "ec2:DeleteSnapshot"),
    *("ec2:CreateTags", "ec2:DeleteTags", "ec2:ModifyNetworkInterfaceAttribute"),
]
_BUCKET_CHANGES = ["s3:DeleteBucket*", "s3:PutBucket*", "s3:PutLifecycleConfiguration", "s3:PutEncryptionConfiguration"]


def _team_policy(role_arn: str, data_bucket_name: str, owner: str = "anthony") -> str:
    """PowerUserAccess minus the core infrastructure; boxes tagged Owner=<owner> stay his (lab.py reuses this)."""
    data = f"arn:aws:s3:::{data_bucket_name}"
    not_his = {"aws:ResourceTag/Owner": owner}
    return json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [
                # PowerUserAccess has no IAM: read IAM, and hand the research role to VMs he starts himself.
                {"Effect": "Allow", "Action": ["iam:Get*", "iam:List*"], "Resource": "*"},
                {"Effect": "Allow", "Action": "iam:PassRole", "Resource": role_arn},
                {"Sid": "NoNetworkChanges", "Effect": "Deny", "Action": _NETWORK, "Resource": "*"},
                {
                    "Sid": "CoreBoxesReadOnly",
                    "Effect": "Deny",
                    "Action": _BOX_CHANGES,
                    "Resource": [f"arn:aws:ec2:*:{ACCOUNT}:{kind}/*" for kind in ("instance", "volume", "snapshot")]
                    + ["arn:aws:ec2:*::snapshot/*"],
                    "Condition": {"StringEquals": _CORE, "StringNotEquals": not_his},
                },
                {
                    "Sid": "NoShellOnCoreBoxes",
                    "Effect": "Deny",
                    "Action": ["ssm:StartSession", "ssm:SendCommand", "ec2-instance-connect:SendSSHPublicKey"],
                    "Resource": f"arn:aws:ec2:*:{ACCOUNT}:instance/*",
                    "Condition": {"StringEquals": _CORE, "StringNotEquals": not_his},
                },
                {
                    "Sid": "NoShellOnCoreBoxesSsmKey",
                    "Effect": "Deny",
                    "Action": ["ssm:StartSession", "ssm:SendCommand"],
                    "Resource": f"arn:aws:ec2:*:{ACCOUNT}:instance/*",
                    "Condition": {
                        "StringEquals": {"ssm:resourceTag/ManagedBy": "pulumi"},
                        "StringNotEquals": {"ssm:resourceTag/Owner": owner},
                    },
                },
                {
                    "Sid": "CoreBucketsKept",
                    "Effect": "Deny",
                    "Action": _BUCKET_CHANGES,
                    "Resource": "arn:aws:s3:::earthgrep-*",
                },
                {
                    "Sid": "IndexReadOnly",
                    "Effect": "Deny",
                    "Action": ["s3:PutObject*", "s3:DeleteObject*", "s3:RestoreObject"],
                    "Resource": [
                        f"{data}/index/*",
                        f"{data}/imagery/*",
                        "arn:aws:s3:::earthgrep-ops-*",
                        "arn:aws:s3:::earthgrep-pulumi-*",
                    ],
                },
                # Production secrets, database dumps and the Pulumi state (and the key that decrypts its secrets).
                {
                    "Sid": "NoProductionSecrets",
                    "Effect": "Deny",
                    "Action": "secretsmanager:GetSecretValue",
                    "Resource": f"arn:aws:secretsmanager:*:{ACCOUNT}:secret:earthgrep/*",
                },
                {
                    "Sid": "NoOpsOrStateReads",
                    "Effect": "Deny",
                    "Action": "s3:GetObject*",
                    "Resource": ["arn:aws:s3:::earthgrep-ops-*/*", "arn:aws:s3:::earthgrep-pulumi-*/*"],
                },
                {
                    "Sid": "NoPulumiKeyDecrypt",
                    "Effect": "Deny",
                    "Action": "kms:Decrypt",
                    "Resource": "*",
                    "Condition": {"ForAnyValue:StringEquals": {"kms:ResourceAliases": "alias/earthgrep-pulumi"}},
                },
                {
                    "Sid": "SecretsAndKeysKept",
                    "Effect": "Deny",
                    "Action": [
                        *(
                            "secretsmanager:DeleteSecret",
                            "secretsmanager:PutSecretValue",
                            "secretsmanager:UpdateSecret",
                        ),
                        *(
                            "kms:ScheduleKeyDeletion",
                            "kms:DisableKey",
                            "kms:PutKeyPolicy",
                            "dlm:Delete*",
                            "dlm:Update*",
                        ),
                    ],
                    "Resource": "*",
                },
            ],
        }
    )


user_role = aws.iam.Role(
    "eg-research-user",
    name="eg-research-user",
    description="Anthony's login (Account Access entitlement): PowerUserAccess minus the core infrastructure",
    max_session_duration=12 * 3600,
    # sts:TagSession is required, or credential retrieval for the entitlement fails (pulumi-aws accountaccess docs).
    assume_role_policy=json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Principal": {"Service": "account-access.amazonaws.com"},
                    "Action": ["sts:AssumeRole", "sts:SetContext", "sts:TagSession"],
                }
            ],
        }
    ),
    tags=tags("eg-research-user"),
)
aws.iam.RolePolicyAttachment(
    "eg-research-user-poweruser", role=user_role.name, policy_arn="arn:aws:iam::aws:policy/PowerUserAccess"
)
aws.iam.RolePolicy(
    "eg-research-user",
    role=user_role.id,
    policy=pulumi.Output.all(role.arn, data_bucket.bucket).apply(lambda a: _team_policy(*a)),
)

email = config.get("anthonyEmail")
if email:
    user = aws.identitystore.User(
        "anthony",
        identity_store_id=IDENTITY_STORE,
        user_name=email,
        display_name="Anthony Sciola",
        name=aws.identitystore.UserNameArgs(given_name="Anthony", family_name="Sciola"),
        emails=aws.identitystore.UserEmailsArgs(value=email, primary=True),
        region=SSO_REGION,
    )
    aws.accountaccess.Entitlement(
        "anthony-research",
        application_arn=access_app.arn,
        region=SSO_REGION,
        entitlement=aws.accountaccess.EntitlementEntitlementArgs(
            principal_role=aws.accountaccess.EntitlementEntitlementPrincipalRoleArgs(
                principal=aws.accountaccess.EntitlementEntitlementPrincipalRolePrincipalArgs(
                    identity_center=aws.accountaccess.EntitlementEntitlementPrincipalRolePrincipalIdentityCenterArgs(
                        user_id=user.user_id
                    )
                ),
                role_arn=user_role.arn,
            )
        ),
    )

if KEEP_VM:
    pulumi.export("research_instance_id", vm.id)
