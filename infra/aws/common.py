"""Names, addresses and tags shared by every module of the stack (blueprint v2)."""

import pulumi
import pulumi_aws as aws

ACCOUNT = aws.get_caller_identity().account_id
REGION = aws.get_region().region
SUFFIX = f"{ACCOUNT}-usw2"  # bucket names are global; keep the account and region in them
STACK = pulumi.get_stack()

# One zone for every box, so no traffic crosses zones.
AZ = "us-west-2b"
VPC_CIDR = "10.40.0.0/16"
SUBNET_CIDR = "10.40.1.0/24"

# Fixed private IPs: known before the boxes exist and kept when a box is replaced.
SEARCH_IP = "10.40.1.12"  # the ARM search box since Dec 2026; the x86 one before it had 10.40.1.10
DATA_IP = "10.40.1.11"
APP_IPS = ("10.40.1.21", "10.40.1.22")


def tags(name: str, **extra: str) -> dict[str, str]:
    return {"Name": name, "Project": "earthgrep", "Stack": STACK, "ManagedBy": "pulumi", **extra}


def secret_arn(name: str) -> str:
    """ARN pattern of a Secrets Manager secret (AWS appends a random 6-character suffix)."""
    return f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:{name}-??????"
