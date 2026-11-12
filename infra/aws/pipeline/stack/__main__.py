"""AWS resources of the SageMaker k-means pipeline (infra/aws/pipeline/README.md).

A separate Pulumi project (`earthgrep-pipeline`, stack `prod`), like earthgrep-monitoring: it never imports the main
`earthgrep` program and owns nothing of it, so a plain `pulumi up` here cannot touch the boxes, buckets or roles of
the product. The pipeline itself is not a Pulumi resource: pipeline.py creates and updates it with the SageMaker SDK.

- bucket earthgrep-pipeline-<account>-usw2: step code (code/), run data (earthgrep-kmeans-nl-40m/<run>/, deleted
  after 30 days), trained models (models/)
- role eg-pipeline: used by the pipeline and by every job it starts (S3 on that bucket only, logs, the W&B key)
- model package group earthgrep-kmeans-nl-40m: the registry the Publish step writes to
- secret earthgrep/pipeline/WANDB_API_KEY: empty container; the value goes in with infra/aws/put-secret.sh
- role eg-pipeline-schedule + schedule: one run a year, on 1 March (AEF years so far appeared during the
  following year; Year = 0 picks whatever is newest then)
- Lambda eg-kmeans-serve + public Function URL + role eg-kmeans-serve: serves the newest Approved model of the group
  (serve/handler.py; AC215 MS3 item 2). Reads only the registry and this bucket; the product never calls it.
"""

import json
from pathlib import Path

import pulumi
import pulumi_aws as aws

if pulumi.get_project() != "earthgrep-pipeline":
    raise ValueError("this program belongs to the earthgrep-pipeline project")

ACCOUNT = aws.get_caller_identity().account_id
REGION = aws.get_region().region
NAME = "earthgrep-kmeans-nl-40m"  # pipeline and model package group (pipeline.py)
BUCKET = f"earthgrep-pipeline-{ACCOUNT}-usw2"  # pipeline.py
WANDB_SECRET = "earthgrep/pipeline/WANDB_API_KEY"  # pipeline.py, steps/train.py
PIPELINE_ARN = f"arn:aws:sagemaker:{REGION}:{ACCOUNT}:pipeline/{NAME}"


def tags(name: str) -> dict[str, str]:
    return {"Name": name, "Project": "earthgrep", "Stack": "pipeline", "ManagedBy": "pulumi"}


def assume(service: str) -> str:
    return json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [{"Effect": "Allow", "Principal": {"Service": service}, "Action": "sts:AssumeRole"}],
        }
    )


bucket = aws.s3.Bucket("pipeline", bucket=BUCKET, force_destroy=True, tags=tags(BUCKET))
aws.s3.BucketPublicAccessBlock(
    "pipeline",
    bucket=bucket.id,
    block_public_acls=True,
    block_public_policy=True,
    ignore_public_acls=True,
    restrict_public_buckets=True,
)
aws.s3.BucketOwnershipControls("pipeline", bucket=bucket.id, rule={"object_ownership": "BucketOwnerEnforced"})
aws.s3.BucketPolicy(
    "pipeline",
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
aws.s3.BucketLifecycleConfiguration(
    "pipeline",
    bucket=bucket.id,
    rules=[
        {"id": "run-data-30-days", "status": "Enabled", "filter": {"prefix": f"{NAME}/"}, "expiration": {"days": 30}},
        {
            "id": "abort-incomplete-uploads",
            "status": "Enabled",
            "filter": {"prefix": ""},
            "abort_incomplete_multipart_upload": {"days_after_initiation": 7},
        },
    ],
)

wandb_secret = aws.secretsmanager.Secret(
    "wandb",
    name=WANDB_SECRET,
    description="Weights & Biases API key for the k-means training job (infra/aws/pipeline)",
    recovery_window_in_days=7,
    tags=tags(WANDB_SECRET),
)

role = aws.iam.Role(
    "pipeline",
    name="eg-pipeline",
    description="SageMaker pipeline and its jobs (infra/aws/pipeline)",
    assume_role_policy=assume("sagemaker.amazonaws.com"),
    max_session_duration=3600,
    tags=tags("eg-pipeline"),
)
aws.iam.RolePolicy(
    "pipeline",
    role=role.id,
    policy=pulumi.Output.all(bucket.arn, wandb_secret.arn, role.arn).apply(
        lambda a: json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {"Sid": "Bucket", "Effect": "Allow", "Action": ["s3:ListBucket", "s3:GetBucketLocation"],
                     "Resource": a[0]},
                    {"Sid": "Objects", "Effect": "Allow",
                     "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload"],
                     "Resource": f"{a[0]}/*"},
                    # the pipeline starts its own jobs and registers the model, all in this account and region
                    {"Sid": "Jobs", "Effect": "Allow",
                     "Action": ["sagemaker:CreateProcessingJob", "sagemaker:DescribeProcessingJob",
                                "sagemaker:StopProcessingJob", "sagemaker:CreateTrainingJob",
                                "sagemaker:DescribeTrainingJob", "sagemaker:StopTrainingJob",
                                "sagemaker:CreateModelPackage", "sagemaker:DescribeModelPackage",
                                "sagemaker:DescribeModelPackageGroup", "sagemaker:UpdateModelPackage",
                                "sagemaker:ListModelPackages",
                                # RegisterModel calls CreateModelPackageGroup first (ignores "already exists")
                                "sagemaker:CreateModelPackageGroup",
                                "sagemaker:AddTags", "sagemaker:ListTags"],
                     "Resource": f"arn:aws:sagemaker:{REGION}:{ACCOUNT}:*"},
                    {"Sid": "PassSelf", "Effect": "Allow", "Action": "iam:PassRole", "Resource": a[2],
                     "Condition": {"StringEquals": {"iam:PassedToService": "sagemaker.amazonaws.com"}}},
                    # AWS's scikit-learn image lives in an AWS-owned ECR registry
                    {"Sid": "Images", "Effect": "Allow",
                     "Action": ["ecr:GetAuthorizationToken", "ecr:BatchCheckLayerAvailability",
                                "ecr:GetDownloadUrlForLayer", "ecr:BatchGetImage"],
                     "Resource": "*"},
                    {"Sid": "Logs", "Effect": "Allow",
                     "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents",
                                "logs:DescribeLogStreams"],
                     "Resource": f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/sagemaker/*"},
                    {"Sid": "Metrics", "Effect": "Allow", "Action": "cloudwatch:PutMetricData", "Resource": "*"},
                    {"Sid": "WandbKey", "Effect": "Allow", "Action": "secretsmanager:GetSecretValue",
                     "Resource": a[1]},
                ],
            }
        )
    ),
)  # fmt: skip

aws.sagemaker.ModelPackageGroup(
    "kmeans",
    model_package_group_name=NAME,
    model_package_group_description="k-means centroids of the Netherlands' 40 m AEF cells, one version per run",
    tags=tags(NAME),
)

schedule_role = aws.iam.Role(
    "pipeline-schedule",
    name="eg-pipeline-schedule",
    description="EventBridge Scheduler: start the k-means pipeline once a year",
    assume_role_policy=assume("scheduler.amazonaws.com"),
    tags=tags("eg-pipeline-schedule"),
)
aws.iam.RolePolicy(
    "pipeline-schedule",
    role=schedule_role.id,
    policy=json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [{"Effect": "Allow", "Action": "sagemaker:StartPipelineExecution", "Resource": PIPELINE_ARN}],
        }
    ),
)
aws.scheduler.Schedule(
    "kmeans-yearly",
    name=f"{NAME}-yearly",
    description="Retrain the k-means model on the newest AEF year (infra/aws/pipeline)",
    schedule_expression="cron(0 9 1 3 ? *)",
    schedule_expression_timezone="America/New_York",
    flexible_time_window={"mode": "OFF"},
    target={
        "arn": PIPELINE_ARN,
        "role_arn": schedule_role.arn,
        "sagemaker_pipeline_parameters": {"pipeline_parameters": [{"name": "Year", "value": "0"}]},
    },
)

# ---- serverless model endpoint (MS3 item 2): Lambda + public Function URL -------------------------------------------
SERVE = "eg-kmeans-serve"
SERVE_CODE = str(Path(__file__).resolve().parent.parent / "serve" / "handler.py")
serve_role = aws.iam.Role(
    "serve",
    name=SERVE,
    description="Lambda that serves the newest approved k-means model (infra/aws/pipeline/serve)",
    assume_role_policy=assume("lambda.amazonaws.com"),
    tags=tags(SERVE),
)
aws.iam.RolePolicy(
    "serve",
    role=serve_role.id,
    policy=bucket.arn.apply(
        lambda arn: json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    # ListModelPackages has no resource type in IAM, so it needs "*"; it only lists, never reads
                    {"Sid": "ListModels", "Effect": "Allow", "Action": "sagemaker:ListModelPackages", "Resource": "*"},
                    {"Sid": "DescribeModel", "Effect": "Allow", "Action": "sagemaker:DescribeModelPackage",
                     "Resource": f"arn:aws:sagemaker:{REGION}:{ACCOUNT}:model-package/{NAME}/*"},
                    # model.tar.gz (models/) and the run's evaluation.json (<pipeline>/<run>/), read only
                    {"Sid": "ReadModel", "Effect": "Allow", "Action": "s3:GetObject",
                     "Resource": [f"{arn}/models/*", f"{arn}/{NAME}/*"]},
                    {"Sid": "Logs", "Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
                     "Resource": f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/lambda/{SERVE}:*"},
                ],
            }
        )
    ),
)  # fmt: skip
serve_logs = aws.cloudwatch.LogGroup(
    "serve", name=f"/aws/lambda/{SERVE}", retention_in_days=30, tags=tags(f"/aws/lambda/{SERVE}")
)
serve_fn = aws.lambda_.Function(
    "serve",
    name=SERVE,
    description="Nearest k-means clusters of an AEF vector, newest approved model (infra/aws/pipeline/serve)",
    role=serve_role.arn,
    runtime="python3.12",
    handler="handler.lambda_handler",
    code=pulumi.AssetArchive({"handler.py": pulumi.FileAsset(SERVE_CODE)}),
    memory_size=512,  # more memory = more CPU; a cold start reads and parses the 1 MB model
    timeout=30,
    environment={"variables": {"MODEL_PACKAGE_GROUP": NAME}},
    tags=tags(SERVE),
    opts=pulumi.ResourceOptions(depends_on=[serve_logs]),
)
serve_url = aws.lambda_.FunctionUrl(
    "serve",
    function_name=serve_fn.name,
    authorization_type="NONE",  # public, so the teaching staff can call it; it serves a toy model, no data
    cors={"allow_origins": ["*"], "allow_methods": ["GET", "POST"], "allow_headers": ["content-type"]},
)
# a public URL needs both statements (AWS, Oct 2025): InvokeFunctionUrl, and InvokeFunction only via the URL
aws.lambda_.Permission(
    "serve-url",
    function=serve_fn.name,
    action="lambda:InvokeFunctionUrl",
    principal="*",
    function_url_auth_type="NONE",
    statement_id="PublicFunctionUrl",
)
aws.lambda_.Permission(
    "serve-invoke",
    function=serve_fn.name,
    action="lambda:InvokeFunction",
    principal="*",
    invoked_via_function_url=True,
    statement_id="PublicFunctionUrlInvoke",
)

pulumi.export("bucket", bucket.bucket)
pulumi.export("role_arn", role.arn)
pulumi.export("pipeline_arn", PIPELINE_ARN)
pulumi.export("serve_url", serve_url.function_url)
