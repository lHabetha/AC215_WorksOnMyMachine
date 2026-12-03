"""Shared pieces of the boxes: AMI, generated secrets, boot-script rendering."""

from pathlib import Path
from string import Template

import pulumi
import pulumi_aws as aws
import pulumi_random as random

from common import tags

# Amazon Linux 2023 (SSM agent and AWS CLI preinstalled). Read once at create; a newer AMI never replaces a box.
AMI_X86 = aws.ssm.get_parameter(name="/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64").value
AMI_ARM = aws.ssm.get_parameter(name="/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64").value

BOOT = Path(__file__).parent / "boot"


def boot_script(name: str, **values: pulumi.Input[str]) -> pulumi.Output[str]:
    """boot/<name>.sh with ${key} replaced; every other $ stays for bash (lowercase keys only)."""
    text = Template((BOOT / f"{name}.sh").read_text())
    return pulumi.Output.all(**values).apply(lambda v: text.safe_substitute(v))


def generated_secret(name: str, length: int = 40) -> aws.secretsmanager.Secret:
    """A random value stored as Secrets Manager earthgrep/shared/<name>. Never printed."""
    value = random.RandomPassword(name, length=length, special=False)
    secret = aws.secretsmanager.Secret(
        name, name=f"earthgrep/shared/{name}", recovery_window_in_days=7, tags=tags(name)
    )
    aws.secretsmanager.SecretVersion(name, secret_id=secret.id, secret_string=value.result)
    return secret


def instance_options(*protect_also: pulumi.Resource) -> pulumi.ResourceOptions:
    # A new AMI or an edited boot script must not replace a running box; re-run boot scripts over SSM instead.
    return pulumi.ResourceOptions(protect=True, ignore_changes=["ami", "user_data"], depends_on=list(protect_also))
