"""Research VM for Anthony (owner: research thread): eg-research-anthony, r7i.2xlarge (8 vCPU, 64 GB) + 300 GB gp3,
Ubuntu 24.04, for his year-over-year change-detection tests. Runbook for him: infra/aws/research/README.md.

No inbound rule and no SSH key: shell and VS Code go through SSM Session Manager (SSH over SSM with a one-minute key
pushed by EC2 Instance Connect). The instance role reads the whole data bucket and writes only research/ in it.
research/idle-stop.sh stops the VM after 12 h without work (no CPU load, no network traffic).

His login: an Identity Center user (us-east-1) with the EarthgrepResearch permission set (PowerUserAccess: every
service except logins, billing and the organisation; plus passing the research role to VMs he starts himself). The
user is only created once `pulumi config set anthonyEmail <email>` is set.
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
        .replace("@IDLE_STOP_SH@", (HERE / "idle-stop.sh").read_text())
    )
)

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
        volume_type="gp3", volume_size=ROOT_GB, encrypted=True, delete_on_termination=True, tags=tags(NAME)
    ),
    metadata_options=aws.ec2.InstanceMetadataOptionsArgs(
        http_tokens="required", http_put_response_hop_limit=2, http_endpoint="enabled"
    ),
    disable_api_termination=True,
    tags=tags(NAME, Role="earthgrep-research", Owner="anthony"),
    # instanceType: Anthony may resize his VM himself (stop, change type, start); Pulumi does not undo it.
    opts=pulumi.ResourceOptions(ignore_changes=["ami", "userData", "instanceType"]),
)

# --- his login: Identity Center (us-east-1) -------------------------------------------------------------------------
sso = aws.ssoadmin.get_instances(region=SSO_REGION)
SSO_ARN, IDENTITY_STORE = sso.arns[0], sso.identity_store_ids[0]

permission_set = aws.ssoadmin.PermissionSet(
    "EarthgrepResearch",
    name="EarthgrepResearch",
    description="Team member: every service except logins, billing and the organisation",
    instance_arn=SSO_ARN,
    session_duration="PT12H",
    region=SSO_REGION,
    tags=tags("EarthgrepResearch"),
)
aws.ssoadmin.ManagedPolicyAttachment(
    "EarthgrepResearch-poweruser",
    instance_arn=SSO_ARN,
    permission_set_arn=permission_set.arn,
    managed_policy_arn="arn:aws:iam::aws:policy/PowerUserAccess",
    region=SSO_REGION,
)
# PowerUserAccess has no IAM: let him read IAM and hand the existing research role to VMs he starts himself.
aws.ssoadmin.PermissionSetInlinePolicy(
    "EarthgrepResearch",
    instance_arn=SSO_ARN,
    permission_set_arn=permission_set.arn,
    region=SSO_REGION,
    inline_policy=role.arn.apply(
        lambda arn: json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {"Effect": "Allow", "Action": ["iam:Get*", "iam:List*"], "Resource": "*"},
                    {"Effect": "Allow", "Action": "iam:PassRole", "Resource": arn},
                ],
            }
        )
    ),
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
    aws.ssoadmin.AccountAssignment(
        "anthony-research",
        instance_arn=SSO_ARN,
        permission_set_arn=permission_set.arn,
        principal_id=user.user_id,
        principal_type="USER",
        target_id=ACCOUNT,
        target_type="AWS_ACCOUNT",
        region=SSO_REGION,
    )

pulumi.export("research_instance_id", vm.id)
