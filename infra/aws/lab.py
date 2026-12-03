"""Agent labs (owner: lab thread): one small VM per teammate who tunes search agent v2 (harness, prompts, benchmark).
Each lab runs the whole app stack (api + agents + its own Postgres and Redis) from any git ref of its owner's choice at
<name>.earthgrep.com, behind the app's own login. Runbook for the owner: infra/aws/lab/README.md.

What a lab shares and what it does not:
- shares the search box (gate :9200, internal token) and the OSM database (data box :5433, user osm_reader,
  read-only). Nothing else on the data box: its Postgres and Redis run on the lab VM, so it never sees the accounts,
  chats or queues of app.earthgrep.com and dev.earthgrep.com;
- reads the data bucket (NAIP footprint index etc.) and writes only lab/<name>/ in it (benchmark runs);
- the Anthropic key is the owner's own, set by him on the VM (`sudo eg-set-key`, lab/vm/set-key.sh), never in AWS
  (Linus, 3 Nov 2026); everything else runs on the team's AWS credits;
- own secrets earthgrep/lab-<name>/*: its password-screen hash and random Postgres/Redis/session passwords. Of the
  shared secrets only those the stack needs (search token, OSM reader, orthophoto keys, the read-only deploy key);
- web: the App VMs' cloudflared (tunnel earthgrep-app) forwards <name>.earthgrep.com to <lab ip>:9000, the only port
  open on the lab VM, and only to the App VMs. One route in the Cloudflare dashboard (lab/README.md), no new tunnel;
- login: like Anthony's (research.py), an Identity Center user + Account Access entitlement to eg-lab-<name>-user:
  PowerUserAccess minus the core infrastructure, with his own VM (tag Owner=<name>) excepted, so he can open a shell
  on it, deploy to it, stop, start and resize it. Created only once the email is filled in below.

Luka Grossmann, approved by Linus on 2 Nov 2026 (thread "Set up Luka's agent testing environment").
"""

import json
from pathlib import Path

import pulumi
import pulumi_aws as aws
import pulumi_random as random

from common import APP_IPS, AZ, DATA_IP, REGION, SEARCH_IP, secret_arn, tags
from network import sg_app, sg_data, sg_search, subnet, vpc
from research import _team_policy
from storage import data_bucket

SSO_REGION = "us-east-1"  # where the Identity Center instance lives
INSTANCE_TYPE = "m7i.large"  # 2 vCPU, 8 GB: one stack (api, agents, Postgres, Redis); the agent waits on I/O
ROOT_GB = 60  # one checkout, images of many branches, build cache, Postgres, traces
PORT = 9000  # the api on the lab VM; the App VMs' cloudflared forwards <name>.earthgrep.com here
OSM_PORT = 5433

# name -> (given name, family name, Google sign-in email or None until known, fixed private IP)
LABS = {
    "luka": ("Luka", "Grossmann", "lucagrossmann@g.harvard.edu", "10.40.1.41"),
}
assert not {ip for *_, ip in LABS.values()} & {SEARCH_IP, DATA_IP, *APP_IPS}

# Shared secrets a lab stack needs (infra/aws/lab/vm/deploy-lab.sh reads exactly these).
SHARED = (
    "SEARCH_INTERNAL_TOKEN",
    "OSM_READER_PASSWORD",
    "DATAFORSYNINGEN_TOKEN",
    "MML_API_KEY",
    "GITHUB_DEPLOY_KEY_B64",
)

# --- network: one group for all labs ------------------------------------------------------------------------------
sg_lab = aws.ec2.SecurityGroup(
    "eg-lab",
    name="eg-lab",
    description="Agent labs: 9000 from the App VMs (cloudflared) only",
    vpc_id=vpc.id,
    egress=[aws.ec2.SecurityGroupEgressArgs(protocol="-1", from_port=0, to_port=0, cidr_blocks=["0.0.0.0/0"])],
    tags=tags("eg-lab"),
)
for rule, group, port, source in (
    ("lab-9000-from-app", sg_lab, PORT, sg_app),
    ("search-9200-from-lab", sg_search, 9200, sg_lab),
    ("data-5433-from-lab", sg_data, OSM_PORT, sg_lab),
):
    aws.vpc.SecurityGroupIngressRule(
        rule,
        security_group_id=group.id,
        referenced_security_group_id=source.id,
        ip_protocol="tcp",
        from_port=port,
        to_port=port,
        tags=tags(rule),
    )

# Ubuntu 24.04 LTS, pinned after the first create (ignore_changes below) as for the App VMs.
ami = aws.ssm.get_parameter(name="/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id")
# The lab VMs were removed on Linus's decision (Dec 2026 AWS cost cut). Roles, secrets and logins stay; set
# KEEP_VMS = True to create fresh VMs again.
KEEP_VMS = False
USER_DATA = (Path(__file__).parent / "lab" / "vm" / "user-data.sh").read_text()

sso = aws.ssoadmin.get_instances(region=SSO_REGION)
SSO_ARN, IDENTITY_STORE = sso.arns[0], sso.identity_store_ids[0]
access_app = aws.accountaccess.get_application(identity_center_instance_arn=SSO_ARN, region=SSO_REGION)

_EC2_TRUST = json.dumps(
    {
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"}, "Action": "sts:AssumeRole"}],
    }
)
# sts:TagSession is required, or credential retrieval for the entitlement fails (pulumi-aws accountaccess docs).
_LOGIN_TRUST = json.dumps(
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
)


def _secret(name: str, value: pulumi.Input[str] | None = None) -> aws.secretsmanager.Secret:
    res = name.replace("/", "-")
    secret = aws.secretsmanager.Secret(res, name=name, recovery_window_in_days=7, tags=tags(res))
    if value is not None:
        aws.secretsmanager.SecretVersion(res, secret_id=secret.id, secret_string=value)
    return secret


def _vm_policy(lab: str, bucket: str) -> str:
    data = f"arn:aws:s3:::{bucket}"
    return json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [
                {"Effect": "Allow", "Action": ["s3:ListBucket", "s3:GetBucketLocation"], "Resource": data},
                {"Effect": "Allow", "Action": "s3:GetObject", "Resource": f"{data}/*"},
                {
                    "Effect": "Allow",
                    "Action": ["s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload"],
                    "Resource": f"{data}/lab/{lab}/*",
                },
                {
                    "Effect": "Allow",
                    "Action": ["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"],
                    "Resource": [secret_arn(f"earthgrep/lab-{lab}/*")]
                    + [secret_arn(f"earthgrep/shared/{n}") for n in SHARED],
                },
            ],
        }
    )


for lab, (given, family, email, ip) in LABS.items():
    name = f"eg-lab-{lab}"

    # Secrets: random passwords for the lab's own Postgres, Redis and sessions; two slots filled by hand.
    for n in ("POSTGRES_PASSWORD", "REDIS_PASSWORD", "EARTHGREP_SESSION_SECRET"):
        _secret(f"earthgrep/lab-{lab}/{n}", random.RandomPassword(f"lab-{lab}-{n}", length=40, special=False).result)
    _secret(f"earthgrep/lab-{lab}/EARTHGREP_APP_PASSWORD_HASH")  # infra/aws/lab/set-password.sh; unlocks first admin

    # The VM's role.
    vm_role = aws.iam.Role(name, name=name, assume_role_policy=_EC2_TRUST, tags=tags(name, Owner=lab))
    aws.iam.RolePolicyAttachment(
        f"{name}-ssm", role=vm_role.name, policy_arn="arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
    )
    aws.iam.RolePolicy(name, role=vm_role.id, policy=data_bucket.bucket.apply(lambda b, lab=lab: _vm_policy(lab, b)))
    profile = aws.iam.InstanceProfile(name, name=name, role=vm_role.name, tags=tags(name, Owner=lab))

    if KEEP_VMS:
        # The VM.
        vm = aws.ec2.Instance(
            name,
            ami=ami.value,
            instance_type=INSTANCE_TYPE,
            availability_zone=AZ,
            subnet_id=subnet.id,
            private_ip=ip,
            vpc_security_group_ids=[sg_lab.id],
            iam_instance_profile=profile.name,
            user_data=data_bucket.bucket.apply(
                lambda b, lab=lab: (
                    USER_DATA.replace("@AWS_REGION@", REGION)
                    .replace("@LAB@", lab)
                    .replace("@EG_DATA_HOST@", DATA_IP)
                    .replace("@EG_SEARCH_HOST@", SEARCH_IP)
                    .replace("@EARTHGREP_STORE@", f"s3://{b}")
                )
            ),
            user_data_replace_on_change=False,  # runs at the first boot only; lab/vm/boot.sh does the rest
            root_block_device=aws.ec2.InstanceRootBlockDeviceArgs(
                volume_type="gp3",
                volume_size=ROOT_GB,
                encrypted=True,
                delete_on_termination=True,
                tags=tags(name, Owner=lab),
            ),
            metadata_options=aws.ec2.InstanceMetadataOptionsArgs(
                http_tokens="required", http_put_response_hop_limit=2, http_endpoint="enabled"
            ),
            disable_api_termination=True,
            tags=tags(name, Role="earthgrep-lab", Owner=lab),
            # instanceType: the owner may resize his VM himself (stop, change type, start); Pulumi does not undo it.
            opts=pulumi.ResourceOptions(ignore_changes=["ami", "userData", "instanceType"]),
        )

    # His login.
    user_role = aws.iam.Role(
        f"{name}-user",
        name=f"{name}-user",
        description=f"{given} {family}'s login (Account Access entitlement): PowerUserAccess minus the core infra",
        max_session_duration=12 * 3600,
        assume_role_policy=_LOGIN_TRUST,
        tags=tags(f"{name}-user"),
    )
    aws.iam.RolePolicyAttachment(
        f"{name}-user-poweruser", role=user_role.name, policy_arn="arn:aws:iam::aws:policy/PowerUserAccess"
    )
    aws.iam.RolePolicy(
        f"{name}-user",
        role=user_role.id,
        policy=pulumi.Output.all(vm_role.arn, data_bucket.bucket).apply(
            lambda a, lab=lab: _team_policy(a[0], a[1], owner=lab)
        ),
    )
    if email:
        user = aws.identitystore.User(
            lab,
            identity_store_id=IDENTITY_STORE,
            user_name=email,
            display_name=f"{given} {family}",
            name=aws.identitystore.UserNameArgs(given_name=given, family_name=family),
            emails=aws.identitystore.UserEmailsArgs(value=email, primary=True),
            region=SSO_REGION,
        )
        aws.accountaccess.Entitlement(
            f"{lab}-lab",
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
    if KEEP_VMS:
        pulumi.export(f"lab_{lab}_instance_id", vm.id)
