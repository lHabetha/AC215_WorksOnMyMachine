"""Search box: im4gn.2xlarge (8 ARM Graviton2 CPUs, 32 GB, 3.75 TB instance-store NVMe at /mnt/index). Until Dec 2026
an i7ie.3xlarge (x86, 12 CPUs, 96 GB, 7.5 TB); moved to cut cost (~$530 vs ~$1,140 a month, rough): the search process
peaked at ~10 GB, and the hot regions + 320 m layers + caches need ~3.4 TB. The NVMe holds the current year at 40 m (hot
regions) and every year at 320 m, refilled from s3://<data_bucket>/ at each boot (boot/search.sh); older 40 m years and
cold regions are read from S3 on demand. The search gate listens on 9200 (from eg-app only, X-Internal-Token).

Nothing on this box is unique: a replacement rebuilds itself from S3.
"""

import pulumi
import pulumi_aws as aws

from boxes import AMI_ARM, boot_script, generated_secret
from common import REGION, SEARCH_IP, tags
from iam import profile_search
from network import sg_search, subnet
from storage import CURRENT_YEAR, data_bucket

search_token = generated_secret("SEARCH_INTERNAL_TOKEN", length=64)

search_box = aws.ec2.Instance(
    "eg-search",
    ami=AMI_ARM,
    instance_type="im4gn.2xlarge",
    subnet_id=subnet.id,
    private_ip=SEARCH_IP,
    vpc_security_group_ids=[sg_search.id],
    iam_instance_profile=profile_search.name,
    disable_api_termination=True,
    metadata_options=aws.ec2.InstanceMetadataOptionsArgs(http_tokens="required", http_put_response_hop_limit=2),
    root_block_device=aws.ec2.InstanceRootBlockDeviceArgs(volume_size=100, volume_type="gp3", encrypted=True),
    user_data=boot_script(
        "search",
        data_bucket=data_bucket.bucket,
        current_year=str(CURRENT_YEAR),
        search_ip=SEARCH_IP,
        region=REGION,
    ),
    tags=tags("eg-search"),
    volume_tags=tags("eg-search-root"),
    # Dec 2026 move to ARM: a new AMI and boot script must REPLACE this box, so unlike instance_options() nothing is
    # ignored here, and the old box goes first (the new one takes the same private IP). Follow-up after the move:
    # back to instance_options(search_token), so a newer AMI never replaces the box again.
    opts=pulumi.ResourceOptions(protect=True, delete_before_replace=True, depends_on=[search_token]),
)

pulumi.export("search_instance_id", search_box.id)
