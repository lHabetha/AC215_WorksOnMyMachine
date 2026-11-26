"""One role + instance profile per kind of box. Every role gets SSM Session Manager (the only shell access), CloudWatch
agent, and write access to its own folder under s3://<ops_bucket>/logs/. Secrets: earthgrep/<scope>/<NAME>.
"""

import json
from collections.abc import Callable

import pulumi
import pulumi_aws as aws

from common import SUFFIX, secret_arn, tags
from storage import data_bucket, ops_bucket

_MANAGED = [
    "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore",
    "arn:aws:iam::aws:policy/CloudWatchAgentServerPolicy",
]
_ASSUME = json.dumps(
    {
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"}, "Action": "sts:AssumeRole"}],
    }
)


def _read_secrets(*scopes: str) -> dict:
    return {
        "Effect": "Allow",
        "Action": ["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"],
        "Resource": [secret_arn(f"earthgrep/{scope}/*") for scope in scopes],
    }


def _list(bucket: str, *prefixes: str) -> dict:
    return {
        "Effect": "Allow",
        "Action": "s3:ListBucket",
        "Resource": f"arn:aws:s3:::{bucket}",
        "Condition": {"StringLike": {"s3:prefix": [f"{p}*" for p in prefixes]}},
    }


def _objects(bucket: str, prefix: str, write: bool) -> dict:
    actions = ["s3:GetObject"] + (["s3:PutObject", "s3:AbortMultipartUpload"] if write else [])
    return {"Effect": "Allow", "Action": actions, "Resource": f"arn:aws:s3:::{bucket}/{prefix}*"}


def _profile(name: str, statements: pulumi.Output) -> aws.iam.InstanceProfile:
    role = aws.iam.Role(name, name=name, assume_role_policy=_ASSUME, tags=tags(name))
    for i, arn in enumerate(_MANAGED):
        aws.iam.RolePolicyAttachment(f"{name}-managed-{i}", role=role.name, policy_arn=arn)
    aws.iam.RolePolicy(
        name,
        role=role.id,
        policy=statements.apply(lambda s: json.dumps({"Version": "2012-10-17", "Statement": s})),
    )
    return aws.iam.InstanceProfile(name, name=name, role=role.name, tags=tags(name))


def _statements(fn: Callable[[str, str], list[dict]]) -> pulumi.Output:
    return pulumi.Output.all(data_bucket.bucket, ops_bucket.bucket).apply(lambda b: fn(*b))


# App VMs: both stacks (app, dev) read their secrets; traces are written; the index and imagery/ are readable.
profile_app = _profile(
    "eg-app",
    _statements(
        lambda data, ops: [
            _read_secrets("shared", "app", "dev"),
            {"Effect": "Allow", "Action": "secretsmanager:ListSecrets", "Resource": "*"},  # names only, no values
            _list(ops, "traces/", "logs/app/"),
            _objects(ops, "traces/", write=True),
            _objects(ops, "logs/app/", write=True),
            _list(data, "index/", "imagery/", "massgis/"),
            _objects(data, "index/", write=False),
            _objects(data, "imagery/", write=False),  # NAIP footprint index (imagery/naip-index/)
            _objects(data, "massgis/", write=False),  # Massachusetts agent imagery (infra/aws/massgis/README.md)
            {  # password reset mail (src/api/earthgrep_api/mail.py), only as noreply@earthgrep.com
                "Effect": "Allow",
                "Action": "ses:SendEmail",
                "Resource": "*",
                "Condition": {"StringEquals": {"ses:FromAddress": "noreply@earthgrep.com"}},
            },
        ]
    ),
)

# Search box: reads the whole index (refills NVMe at boot, reads older years on demand) and the change store
# (history/, infra/aws/history.py).
profile_search = _profile(
    "eg-search",
    _statements(
        lambda data, ops: [
            _read_secrets("shared"),
            _list(data, "index/", "history/", "massgis/"),
            _objects(data, "index/", write=False),
            _objects(data, "history/", write=False),
            _objects(data, "massgis/", write=False),  # MassGIS imagery -> /mnt/index/massgis (massgis/to-nvme.sh)
            _list(ops, "logs/search/"),
            _objects(ops, "logs/search/", write=True),
        ]
    ),
)

# Data box: writes Postgres dumps (create-only; old dumps expire by lifecycle, nothing is deleted from the box).
# It is also where long jobs run (infra/aws/ops/run.sh): an instance role never expires, unlike the Mac's `aws login`
# session. So it may write the index (copies, new builds) and read the world-build outputs in the test bucket.
MASSGIS_BUCKET = "download.massgis.digital.mass.gov"  # public, owned by MassGIS (Massachusetts), not by us
TEST_BUCKET = f"earthgrep-test-{SUFFIX}"  # world-build outputs (experiments/aws-320m), not managed by Pulumi
profile_data = _profile(
    "eg-data",
    _statements(
        lambda data, ops: [
            _read_secrets("shared"),
            _list(ops, "backups/postgres/", "logs/data/"),
            _objects(ops, "backups/postgres/", write=True),
            _objects(ops, "logs/data/", write=True),
            _list(data, "index/", "massgis/"),
            _objects(data, "index/", write=True),
            _objects(data, "massgis/", write=True),  # MassGIS archive copy (infra/aws/massgis/copy-raw.sh)
            # MassGIS's public bucket (us-east-1): a server-side copy needs read on the source in our own policy too
            {"Effect": "Allow", "Action": "s3:ListBucket", "Resource": f"arn:aws:s3:::{MASSGIS_BUCKET}"},
            {
                "Effect": "Allow",
                "Action": ["s3:GetObject", "s3:GetObjectTagging"],
                "Resource": f"arn:aws:s3:::{MASSGIS_BUCKET}/images/*",
            },
            _list(TEST_BUCKET, "worldbuild/"),
            _objects(TEST_BUCKET, "worldbuild/", write=False),
            # aws s3 sync/cp copies object tags
            {"Effect": "Allow", "Action": "s3:GetObjectTagging", "Resource": f"arn:aws:s3:::{TEST_BUCKET}/*"},
            {"Effect": "Allow", "Action": "s3:PutObjectTagging", "Resource": f"arn:aws:s3:::{data}/index/*"},
            {"Effect": "Allow", "Action": "s3:PutObjectTagging", "Resource": f"arn:aws:s3:::{data}/massgis/*"},
        ]
    ),
)


# Ops runner (infra/aws/ops/ops-runner.sh, on the data box): merged step files on main run allowlisted deploy.sh /
# confirm-email.sh commands, which work through SSM Run Command on the App VMs. So the data box may send shell
# commands, but only the AWS-RunShellScript document and only to instances tagged Role=earthgrep-app-vm. It writes each
# step's status JSON to s3://<ops>/status/ops/, which the App VMs read for GET /api/v1/ops/status (ops_status.py),
# together with the recluster runner's logs and DONE/FAILED markers under s3://<data>/history/recluster/.
def _ops_runner(data: str, ops: str) -> list[dict]:
    return [
        {
            "Effect": "Allow",
            "Action": "ssm:SendCommand",
            "Resource": "arn:aws:ssm:*:*:document/AWS-RunShellScript",
        },
        {
            "Effect": "Allow",
            "Action": "ssm:SendCommand",
            "Resource": "arn:aws:ec2:*:*:instance/*",
            "Condition": {"StringEquals": {"ssm:resourceTag/Role": "earthgrep-app-vm"}},
        },
        {"Effect": "Allow", "Action": ["ssm:GetCommandInvocation", "ec2:DescribeInstances"], "Resource": "*"},
        _list(ops, "status/ops/"),
        _objects(ops, "status/ops/", write=True),
    ]


def _ops_status(data: str, ops: str) -> list[dict]:
    return [
        _list(ops, "status/"),
        _objects(ops, "status/", write=False),
        _list(data, "history/recluster/"),
        _objects(data, "history/recluster/", write=False),
    ]


for _name, _profile_of, _fn in (
    ("eg-data-ops-runner", profile_data, _ops_runner),
    ("eg-app-ops-status", profile_app, _ops_status),
):
    aws.iam.RolePolicy(
        _name,
        role=_profile_of.role,
        policy=_statements(_fn).apply(lambda s: json.dumps({"Version": "2012-10-17", "Statement": s})),
    )
