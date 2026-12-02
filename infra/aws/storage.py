"""Two buckets. data: the index (s3://<data_bucket>/index/l{40,320}-{year}/<build_id>/). ops: backups/, traces/, logs/.

40 m layers of every year but the current one move to Glacier Instant Retrieval 30 days after upload (Dec 2026, cost
cut; before: Standard-IA). Same millisecond GETs as Standard-IA at about a third of its storage price; reads cost
~$0.03/GB instead of ~$0.01 and the minimum is 90 days. Copy jobs still write them as Standard-IA, the rule moves them
on. 320 m layers stay Standard: they are small and read at every boot of the search box.

Rollback copies replaced by the Nov 2026 recluster (docs/ms5/recluster.md) go to Deep Archive (ARCHIVED below): kept
for a rollback, but a restore takes 12-48 h and they are billed for at least 180 days.
"""

import json

import pulumi
import pulumi_aws as aws

from common import SUFFIX, tags

config = pulumi.Config()
CURRENT_YEAR = config.get_int("currentYear") or 2025
IA_YEARS = range(2017, CURRENT_YEAR)
# Rollback copies of the builds the Nov 2026 recluster replaced (live since 27 Nov 2026); nothing reads them.
ARCHIVED = {
    "old-store-20261105": "history/build/20261105T101341Z/",  # change store history-tau0.90-k262144-20261105T182442Z
    "old-l40-2025-20261026": "index/l40-2025/aef-v1-2025-l40-k65536-ae-20261026T062643Z/",
}


def _bucket(name: str, versioned: bool) -> aws.s3.Bucket:
    bucket = aws.s3.Bucket(name, bucket=f"{name}-{SUFFIX}", tags=tags(name), opts=pulumi.ResourceOptions(protect=True))
    aws.s3.BucketPublicAccessBlock(
        name,
        bucket=bucket.id,
        block_public_acls=True,
        block_public_policy=True,
        ignore_public_acls=True,
        restrict_public_buckets=True,
    )
    aws.s3.BucketOwnershipControls(
        name, bucket=bucket.id, rule=aws.s3.BucketOwnershipControlsRuleArgs(object_ownership="BucketOwnerEnforced")
    )
    aws.s3.BucketVersioning(
        name,
        bucket=bucket.id,
        versioning_configuration=aws.s3.BucketVersioningVersioningConfigurationArgs(
            status="Enabled" if versioned else "Suspended"
        ),
    )
    aws.s3.BucketPolicy(
        name,
        bucket=bucket.id,
        policy=bucket.arn.apply(
            lambda arn: json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Sid": "TlsOnly",
                            "Effect": "Deny",
                            "Principal": "*",
                            "Action": "s3:*",
                            "Resource": [arn, f"{arn}/*"],
                            "Condition": {"Bool": {"aws:SecureTransport": "false"}},
                        }
                    ],
                }
            )
        ),
    )
    return bucket


def _abort_uploads(rule_id: str = "abort-incomplete-uploads") -> aws.s3.BucketLifecycleConfigurationRuleArgs:
    return aws.s3.BucketLifecycleConfigurationRuleArgs(
        id=rule_id,
        status="Enabled",
        filter=aws.s3.BucketLifecycleConfigurationRuleFilterArgs(prefix=""),
        abort_incomplete_multipart_upload=aws.s3.BucketLifecycleConfigurationRuleAbortIncompleteMultipartUploadArgs(
            days_after_initiation=7
        ),
    )


def _expire(rule_id: str, prefix: str, days: int) -> aws.s3.BucketLifecycleConfigurationRuleArgs:
    return aws.s3.BucketLifecycleConfigurationRuleArgs(
        id=rule_id,
        status="Enabled",
        filter=aws.s3.BucketLifecycleConfigurationRuleFilterArgs(prefix=prefix),
        expiration=aws.s3.BucketLifecycleConfigurationRuleExpirationArgs(days=days),
        noncurrent_version_expiration=aws.s3.BucketLifecycleConfigurationRuleNoncurrentVersionExpirationArgs(
            noncurrent_days=7
        ),
    )


data_bucket = _bucket("earthgrep-data", versioned=False)  # rebuildable from the world build; versions would double it
aws.s3.BucketLifecycleConfiguration(
    "earthgrep-data",
    bucket=data_bucket.id,
    rules=[
        _abort_uploads(),
        *[
            aws.s3.BucketLifecycleConfigurationRuleArgs(
                id=f"l40-{year}-to-glacier-ir",
                status="Enabled",
                filter=aws.s3.BucketLifecycleConfigurationRuleFilterArgs(prefix=f"index/l40-{year}/"),
                transitions=[
                    aws.s3.BucketLifecycleConfigurationRuleTransitionArgs(days=30, storage_class="GLACIER_IR")
                ],
            )
            for year in IA_YEARS
        ],
        *[
            aws.s3.BucketLifecycleConfigurationRuleArgs(
                id=f"archive-{rule_id}",
                status="Enabled",
                filter=aws.s3.BucketLifecycleConfigurationRuleFilterArgs(prefix=prefix),
                transitions=[
                    aws.s3.BucketLifecycleConfigurationRuleTransitionArgs(days=0, storage_class="DEEP_ARCHIVE")
                ],
            )
            for rule_id, prefix in ARCHIVED.items()
        ],
    ],
)

ops_bucket = _bucket("earthgrep-ops", versioned=True)
aws.s3.BucketLifecycleConfiguration(
    "earthgrep-ops",
    bucket=ops_bucket.id,
    rules=[
        _abort_uploads(),
        aws.s3.BucketLifecycleConfigurationRuleArgs(
            id="noncurrent-30d",
            status="Enabled",
            filter=aws.s3.BucketLifecycleConfigurationRuleFilterArgs(prefix=""),
            noncurrent_version_expiration=aws.s3.BucketLifecycleConfigurationRuleNoncurrentVersionExpirationArgs(
                noncurrent_days=30
            ),
        ),
        _expire("backups-hourly", "backups/postgres/hourly/", 7),
        _expire("backups-daily", "backups/postgres/daily/", 90),
        _expire("logs", "logs/", 90),
        aws.s3.BucketLifecycleConfigurationRuleArgs(
            id="traces-to-ia",
            status="Enabled",
            filter=aws.s3.BucketLifecycleConfigurationRuleFilterArgs(prefix="traces/"),
            transitions=[aws.s3.BucketLifecycleConfigurationRuleTransitionArgs(days=30, storage_class="STANDARD_IA")],
        ),
    ],
)
