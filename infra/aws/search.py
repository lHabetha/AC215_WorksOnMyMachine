"""Search box: i7ie.2xlarge (8 CPUs, 64 GB, 5 TB instance-store NVMe in RAID 0 at /mnt/index); an i7ie.3xlarge (96 GB,
7.5 TB) until Dec 2026, downsized to cut cost (hot regions + 320 m layers need ~3.5 TB). The NVMe holds the current
year at 40 m (hot regions) and every year at 320 m, refilled from s3://<data_bucket>/ at each boot (boot/search.sh);
older 40 m years and cold regions are read from S3 on demand. The search gate listens on 9200 (from eg-app only,
X-Internal-Token).

Nothing on this box is unique: a replacement rebuilds itself from S3.
"""

import pulumi
import pulumi_aws as aws

from boxes import AMI_X86, boot_script, generated_secret, instance_options
from common import REGION, SEARCH_IP, tags
from iam import profile_search
from network import sg_search, subnet
from storage import CURRENT_YEAR, data_bucket

search_token = generated_secret("SEARCH_INTERNAL_TOKEN", length=64)

search_box = aws.ec2.Instance(
    "eg-search",
    ami=AMI_X86,
    instance_type="i7ie.2xlarge",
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
    opts=instance_options(search_token),
)

pulumi.export("search_instance_id", search_box.id)
