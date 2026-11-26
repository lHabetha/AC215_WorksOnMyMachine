"""App VMs (owner: app/dev thread): eg-app-1 and eg-app-2, m7i.large at 10.40.1.21/.22. Each runs both stacks (app on
127.0.0.1:9000, dev on 127.0.0.1:9001) and one cloudflared connector. Runbook: infra/aws/app/README.md.

Also the per-stack secrets: earthgrep/<app|dev>/POSTGRES_PASSWORD and EARTHGREP_SESSION_SECRET (random, [A-Za-z0-9]
because they go into URLs), and the empty slot EARTHGREP_APP_PASSWORD_HASH that infra/aws/app/set-password.sh fills.
The VMs boot from infra/aws/app/vm/user-data.sh; everything after that comes from the repo (vm/boot.sh, every boot).
"""

from pathlib import Path

import pulumi
import pulumi_aws as aws
import pulumi_random as random

from common import APP_IPS, AZ, DATA_IP, REGION, SEARCH_IP, tags
from iam import profile_app
from network import sg_app, subnet
from storage import data_bucket

INSTANCE_TYPE = "m7i.large"  # 2 vCPU, 8 GB: two stacks of api + agents (I/O-bound) and the tunnel
ROOT_GB = 60  # two checkouts, two sets of images, build cache, logs
STACKS = ("app", "dev")


def _secret(name: str, value: pulumi.Input[str] | None = None) -> aws.secretsmanager.Secret:
    secret = aws.secretsmanager.Secret(
        name.replace("/", "-"), name=name, recovery_window_in_days=7, tags=tags(name.replace("/", "-"))
    )
    if value is not None:
        aws.secretsmanager.SecretVersion(name.replace("/", "-"), secret_id=secret.id, secret_string=value)
    return secret


def _random(name: str) -> pulumi.Output[str]:
    return random.RandomPassword(name, length=40, special=False).result


for stack in STACKS:
    _secret(f"earthgrep/{stack}/POSTGRES_PASSWORD", _random(f"{stack}-postgres-password"))
    _secret(f"earthgrep/{stack}/EARTHGREP_SESSION_SECRET", _random(f"{stack}-session-secret"))
    _secret(f"earthgrep/{stack}/EARTHGREP_APP_PASSWORD_HASH")  # value: set-password.sh (empty = nobody gets in)

# Join token of the k3s cluster over the App VMs (infra/aws/app/vm/k3s-install.sh reads it on both VMs).
_secret("earthgrep/shared/K3S_TOKEN", _random("k3s-token"))

# Read-only GitHub deploy key the VMs clone the private repo with; value: infra/aws/app/deploy-key.sh.
_secret("earthgrep/shared/GITHUB_DEPLOY_KEY_B64")

# Ubuntu 24.04 LTS from Canonical's public SSM parameter. Pinned after the first create (ignore_changes below), so a
# new AMI release never replaces a running VM; security updates come from unattended-upgrades instead.
ami = aws.ssm.get_parameter(name="/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id")

user_data = (
    (Path(__file__).parent / "app" / "vm" / "user-data.sh")
    .read_text()
    .replace("@AWS_REGION@", REGION)
    .replace("@EG_DATA_HOST@", DATA_IP)
    .replace("@EG_SEARCH_HOST@", SEARCH_IP)
)

app_vms = []
for i, ip in enumerate(APP_IPS, start=1):
    name = f"eg-app-{i}"
    vm = aws.ec2.Instance(
        name,
        ami=ami.value,
        instance_type=INSTANCE_TYPE,
        availability_zone=AZ,
        subnet_id=subnet.id,
        private_ip=ip,
        vpc_security_group_ids=[sg_app.id],
        iam_instance_profile=profile_app.name,
        user_data=data_bucket.bucket.apply(lambda b: user_data.replace("@EARTHGREP_STORE@", f"s3://{b}")),
        user_data_replace_on_change=False,  # user data only runs at the first boot; vm/boot.sh does the rest
        root_block_device=aws.ec2.InstanceRootBlockDeviceArgs(
            volume_type="gp3", volume_size=ROOT_GB, encrypted=True, delete_on_termination=True, tags=tags(name)
        ),
        # IMDSv2 only; hop limit 2 so containers (agents writing traces) can use the instance role too.
        metadata_options=aws.ec2.InstanceMetadataOptionsArgs(
            http_tokens="required", http_put_response_hop_limit=2, http_endpoint="enabled"
        ),
        maintenance_options=aws.ec2.InstanceMaintenanceOptionsArgs(auto_recovery="default"),
        disable_api_termination=True,
        tags=tags(name, Role="earthgrep-app-vm"),
        opts=pulumi.ResourceOptions(ignore_changes=["ami", "userData"]),
    )
    app_vms.append(vm)

pulumi.export("app_instance_ids", [vm.id for vm in app_vms])
