"""Data box: r7i.xlarge (4 CPUs, 32 GB) + 1 TB gp3 at /data. One Postgres 16 server with PostGIS (databases
earthgrep_app, earthgrep_dev, osm) and Redis (db 0 = app, db 1 = dev); boot script boot/data.sh.

Recovery: hourly dumps of earthgrep_app/earthgrep_dev in s3://<ops_bucket>/backups/postgres/ and daily snapshots of
the data volume (7 kept). The volume is a separate, protected resource: replacing the box keeps the data.
"""

import json

import pulumi
import pulumi_aws as aws

from boxes import AMI_X86, boot_script, generated_secret, instance_options
from common import AZ, DATA_IP, REGION, tags
from iam import profile_data
from network import sg_data, subnet
from storage import ops_bucket

pg_admin = generated_secret("POSTGRES_ADMIN_PASSWORD")
redis_password = generated_secret("REDIS_PASSWORD")

data_volume = aws.ebs.Volume(
    "eg-data-volume",
    availability_zone=AZ,
    size=1024,
    type="gp3",
    iops=3000,
    throughput=250,
    encrypted=True,
    tags=tags("eg-data", Snapshot="daily"),
    opts=pulumi.ResourceOptions(protect=True),
)

data_box = aws.ec2.Instance(
    "eg-data",
    ami=AMI_X86,
    instance_type="r7i.xlarge",
    subnet_id=subnet.id,
    private_ip=DATA_IP,
    vpc_security_group_ids=[sg_data.id],
    iam_instance_profile=profile_data.name,
    disable_api_termination=True,
    metadata_options=aws.ec2.InstanceMetadataOptionsArgs(http_tokens="required", http_put_response_hop_limit=2),
    root_block_device=aws.ec2.InstanceRootBlockDeviceArgs(volume_size=40, volume_type="gp3", encrypted=True),
    user_data=boot_script(
        "data", volume_id=data_volume.id, ops_bucket=ops_bucket.bucket, data_ip=DATA_IP, region=REGION
    ),
    tags=tags("eg-data"),
    volume_tags=tags("eg-data-root"),
    opts=instance_options(pg_admin, redis_password),
)

aws.ec2.VolumeAttachment("eg-data-volume", device_name="/dev/sdf", volume_id=data_volume.id, instance_id=data_box.id)

# Daily snapshots of every volume tagged Snapshot=daily, 7 kept.
_dlm_role = aws.iam.Role(
    "eg-dlm",
    name="eg-dlm",
    assume_role_policy=json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [
                {"Effect": "Allow", "Principal": {"Service": "dlm.amazonaws.com"}, "Action": "sts:AssumeRole"}
            ],
        }
    ),
    tags=tags("eg-dlm"),
)
aws.iam.RolePolicyAttachment(
    "eg-dlm",
    role=_dlm_role.name,
    policy_arn="arn:aws:iam::aws:policy/service-role/AWSDataLifecycleManagerServiceRole",
)
aws.dlm.LifecyclePolicy(
    "eg-daily-snapshots",
    description="Earthgrep daily volume snapshots - 7 kept",
    execution_role_arn=_dlm_role.arn,
    state="ENABLED",
    policy_details=aws.dlm.LifecyclePolicyPolicyDetailsArgs(
        resource_types=["VOLUME"],
        target_tags={"Snapshot": "daily"},
        schedules=[
            aws.dlm.LifecyclePolicyPolicyDetailsScheduleArgs(
                name="daily-0800-utc",
                create_rule=aws.dlm.LifecyclePolicyPolicyDetailsScheduleCreateRuleArgs(
                    interval=24, interval_unit="HOURS", times="08:00"
                ),
                retain_rule=aws.dlm.LifecyclePolicyPolicyDetailsScheduleRetainRuleArgs(count=7),
                copy_tags=True,
            )
        ],
    ),
    tags=tags("eg-daily-snapshots"),
)

pulumi.export("data_instance_id", data_box.id)
