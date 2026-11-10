"""The yearly k-means retraining as a SageMaker Pipeline (AC215 MS3: serverless training, ML workflow).

    GetData -> ValidateData -> TrainKMeans -> Evaluate -> QualityGate -> Publish (model registry, Approved)
                                                                    \\-> BelowThreshold (fail)

A scaled-down copy of what a new AEF year means for Earthgrep: pull the newest year, check it, retrain the k-means
model, evaluate it on held-out cells, and publish it as a versioned, approved model. Scaled down: the Netherlands
instead of the world, k = 4,096 instead of 65,536. Publish only registers the model (S3 + SageMaker Model
Registry); nothing loads it, so the live search box never changes. README.md in this folder has the runbook.

Run on the Mac with an Earthgrep admin login (the SageMaker SDK v2 does not install on the workspace's Python 3.14):

    aws login --profile earthgrep-mgmt
    sdk() { uv run --no-project --python 3.12 --with sagemaker==2.257.7 python infra/aws/pipeline/pipeline.py "$@"; }
    sdk upsert          # create or update the pipeline definition
    sdk start           # one run (newest year); --year 2024 for another
    sdk status          # steps of the latest run
    sdk definition      # print the pipeline JSON without a login (add: --with moto, which fakes S3)
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

os.environ.setdefault("SAGEMAKER_SUPPRESS_V2_WARNING", "1")
# The SDK logs INFO lines to stdout (sagemaker.config, set only while a logger has no level): keep stdout for output.
for _name in ("sagemaker", "sagemaker.config", "botocore.credentials"):
    logging.getLogger(_name).setLevel(logging.WARNING)
os.environ.setdefault("SAGEMAKER_USER_CONFIG_OVERRIDE", str(Path(__file__).resolve().parent / "sagemaker-config.yaml"))

ACCOUNT = "094028239533"  # Earthgrep Management Account; never Linus's personal account (5085...)
REGION = "us-west-2"
NAME = "earthgrep-kmeans-nl-40m"  # pipeline and model package group (stack/__main__.py)
BUCKET = f"earthgrep-pipeline-{ACCOUNT}-usw2"  # stack/__main__.py
ROLE_ARN = f"arn:aws:iam::{ACCOUNT}:role/eg-pipeline"  # stack/__main__.py
WANDB_SECRET = "earthgrep/pipeline/WANDB_API_KEY"
SKLEARN_VERSION = "1.4-2"  # AWS's scikit-learn container (numpy, pandas, boto3); steps/requirements.txt adds the rest
DATA_INSTANCE = "ml.m5.4xlarge"  # 16 vCPU, 64 GB: 24 tiles read in parallel, ~1.5 GB of vectors in memory
SMALL_INSTANCE = "ml.m5.xlarge"
HERE = Path(__file__).resolve().parent
STEPS = HERE / "steps"


def ipv4_only() -> None:
    """IPv6 to AWS is black-holed on Linus's Mac network (infra/aws/common.sh): resolve IPv4 addresses only."""
    real = socket.getaddrinfo

    def v4(host, port, family=0, type=0, proto=0, flags=0):  # noqa: ANN001, ANN202
        return real(host, port, socket.AF_INET, type, proto, flags)

    socket.getaddrinfo = v4


def git_sha() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def session(offline: bool = False):  # noqa: ANN201
    import boto3
    from sagemaker.workflow.pipeline_context import PipelineSession

    if offline:  # `definition` without a login: moto fakes S3, where the SDK uploads steps/
        from moto import mock_aws

        mock_aws().start()
        boto = boto3.Session(aws_access_key_id="testing", aws_secret_access_key="testing", region_name=REGION)
        boto.client("s3").create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": REGION})
    else:
        boto = boto3.Session(profile_name=os.environ.get("AWS_PROFILE", "earthgrep-mgmt"), region_name=REGION)
        got = boto.client("sts").get_caller_identity()["Account"]
        if got != ACCOUNT:
            sys.exit(f"refusing: this login is account {got}, expected {ACCOUNT}")
    return PipelineSession(boto_session=boto, default_bucket=BUCKET)


def build(sess, offline: bool = False):  # noqa: ANN001, ANN201
    """The pipeline object. Every step runs in AWS's scikit-learn container with steps/ as its code."""
    from sagemaker import image_uris
    from sagemaker.inputs import TrainingInput
    from sagemaker.model import Model
    from sagemaker.model_metrics import MetricsSource, ModelMetrics
    from sagemaker.processing import FrameworkProcessor, ProcessingInput, ProcessingOutput
    from sagemaker.sklearn.estimator import SKLearn
    from sagemaker.workflow.condition_step import ConditionStep
    from sagemaker.workflow.conditions import ConditionGreaterThanOrEqualTo
    from sagemaker.workflow.fail_step import FailStep
    from sagemaker.workflow.functions import Join, JsonGet
    from sagemaker.workflow.model_step import ModelStep
    from sagemaker.workflow.parameters import ParameterFloat, ParameterInteger
    from sagemaker.workflow.pipeline import Pipeline
    from sagemaker.workflow.pipeline_definition_config import PipelineDefinitionConfig
    from sagemaker.workflow.properties import PropertyFile
    from sagemaker.workflow.steps import CacheConfig, ProcessingStep, TrainingStep

    year = ParameterInteger(name="Year", default_value=0)  # 0 = the newest year in the AEF index
    k = ParameterInteger(name="K", default_value=4096)
    sample = ParameterInteger(name="SampleSize", default_value=2_000_000)
    min_cos = ParameterFloat(name="MinMeanCosine", default_value=0.9)
    sha = "offline" if offline else git_sha()
    env = {"EARTHGREP_GIT_SHA": sha}
    no_cache = CacheConfig(enable_caching=False)

    def processor(instance: str, base: str) -> FrameworkProcessor:
        return FrameworkProcessor(
            estimator_cls=SKLearn,
            framework_version=SKLEARN_VERSION,
            py_version="py3",
            role=ROLE_ARN,
            instance_type=instance,
            instance_count=1,
            volume_size_in_gb=30,
            max_runtime_in_seconds=3600,
            base_job_name=base,
            env=env,
            sagemaker_session=sess,
            code_location=f"s3://{BUCKET}/code",
        )

    get_data = ProcessingStep(
        name="GetData",
        description="Newest AEF year, Netherlands, 40 m cells from the Source Cooperative mirror; 5 % held out",
        step_args=processor(DATA_INSTANCE, "eg-kmeans-getdata").run(
            code="fetch.py",
            source_dir=str(STEPS),
            outputs=[ProcessingOutput(output_name="data", source="/opt/ml/processing/output/data")],
            arguments=["--year", year.to_string(), "--workers", "12"],
        ),
        cache_config=no_cache,
    )
    data_uri = get_data.properties.ProcessingOutputConfig.Outputs["data"].S3Output.S3Uri

    validate = ProcessingStep(
        name="ValidateData",
        description="Shape, masked rows, unit length, coverage of the Netherlands; fails the run on a bad check",
        step_args=processor(SMALL_INSTANCE, "eg-kmeans-validate").run(
            code="validate.py",
            source_dir=str(STEPS),
            inputs=[ProcessingInput(source=data_uri, destination="/opt/ml/processing/input/data")],
            outputs=[ProcessingOutput(output_name="validation", source="/opt/ml/processing/output/validation")],
        ),
        cache_config=no_cache,
    )

    estimator = SKLearn(
        entry_point="train.py",
        source_dir=str(STEPS),
        framework_version=SKLEARN_VERSION,
        py_version="py3",
        role=ROLE_ARN,
        instance_type=DATA_INSTANCE,
        instance_count=1,
        volume_size_in_gb=30,
        max_run=3600,
        base_job_name="eg-kmeans-train",
        output_path=f"s3://{BUCKET}/models/{NAME}",
        code_location=f"s3://{BUCKET}/code",
        hyperparameters={"k": k, "sample-size": sample, "seed": 0, "wandb-secret": WANDB_SECRET},
        environment=env,
        sagemaker_session=sess,
    )
    train = TrainingStep(
        name="TrainKMeans",
        description="Spherical k-means (k = 4,096) on 2 M training cells, tracked in W&B",
        step_args=estimator.fit({"train": TrainingInput(s3_data=data_uri)}),
        depends_on=[validate],
        cache_config=no_cache,
    )
    model_uri = train.properties.ModelArtifacts.S3ModelArtifacts

    report = PropertyFile(name="EvaluationReport", output_name="evaluation", path="evaluation.json")
    evaluate = ProcessingStep(
        name="Evaluate",
        description="Mean cosine of the held-out cells to their nearest centroid",
        step_args=processor(SMALL_INSTANCE, "eg-kmeans-evaluate").run(
            code="evaluate.py",
            source_dir=str(STEPS),
            inputs=[
                ProcessingInput(source=model_uri, destination="/opt/ml/processing/input/model"),
                ProcessingInput(source=data_uri, destination="/opt/ml/processing/input/data"),
            ],
            outputs=[ProcessingOutput(output_name="evaluation", source="/opt/ml/processing/output/evaluation")],
        ),
        property_files=[report],
        cache_config=no_cache,
    )
    eval_uri = evaluate.properties.ProcessingOutputConfig.Outputs["evaluation"].S3Output.S3Uri

    # Publish = register the model as an approved version in the registry. There is deliberately no endpoint and no
    # copy into the search box's index/ prefix: the live product never reads this model.
    image = (
        "246618743249.dkr.ecr.us-west-2.amazonaws.com/sagemaker-scikit-learn:1.4-2-cpu-py3"
        if offline
        else image_uris.retrieve("sklearn", REGION, version=SKLEARN_VERSION, py_version="py3")
    )
    publish = ModelStep(
        name="Publish",
        step_args=Model(image_uri=image, model_data=model_uri, role=ROLE_ARN, sagemaker_session=sess).register(
            content_types=["application/json"],
            response_types=["application/json"],
            inference_instances=[SMALL_INSTANCE],
            transform_instances=[SMALL_INSTANCE],
            model_package_group_name=NAME,
            approval_status="Approved",
            description="k-means centroids of the Netherlands' 40 m AEF cells (scaled-down yearly retraining)",
            model_metrics=ModelMetrics(
                model_statistics=MetricsSource(
                    s3_uri=Join(on="/", values=[eval_uri, "evaluation.json"]), content_type="application/json"
                )
            ),
        ),
    )
    below = FailStep(
        name="BelowThreshold",
        error_message=Join(
            on=" ",
            values=[
                "held-out mean cosine",
                JsonGet(step_name=evaluate.name, property_file=report, json_path="mean_cosine"),
                "is below",
                min_cos,
            ],
        ),
    )
    gate = ConditionStep(
        name="QualityGate",
        conditions=[
            ConditionGreaterThanOrEqualTo(
                left=JsonGet(step_name=evaluate.name, property_file=report, json_path="mean_cosine"), right=min_cos
            )
        ],
        if_steps=[publish],
        else_steps=[below],
    )
    return Pipeline(
        name=NAME,
        parameters=[year, k, sample, min_cos],
        steps=[get_data, validate, train, evaluate, gate],
        sagemaker_session=sess,
        pipeline_definition_config=PipelineDefinitionConfig(use_custom_job_prefix=True),
    )


def status(sess) -> None:  # noqa: ANN001
    sm = sess.sagemaker_client
    execs = sm.list_pipeline_executions(PipelineName=NAME, SortBy="CreationTime", SortOrder="Descending")
    if not execs["PipelineExecutionSummaries"]:
        print("no runs yet")
        return
    e = execs["PipelineExecutionSummaries"][0]
    print(f"{e['PipelineExecutionArn'].rsplit('/', 1)[-1]}  {e['PipelineExecutionStatus']}  started {e['StartTime']}")
    steps = sm.list_pipeline_execution_steps(PipelineExecutionArn=e["PipelineExecutionArn"], SortOrder="Ascending")
    for s in steps["PipelineExecutionSteps"]:
        took = (s["EndTime"] - s["StartTime"]).seconds if s.get("EndTime") and s.get("StartTime") else None
        why = f"  {s['FailureReason'][:200]}" if s.get("FailureReason") else ""
        print(f"  {s['StepName']:<15} {s['StepStatus']:<10} {'' if took is None else f'{took} s'}{why}")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("cmd", choices=["definition", "upsert", "start", "status"])
    p.add_argument("--year", type=int, default=0, help="start: AEF year (0 = newest)")
    p.add_argument("--wait", action="store_true", help="start: poll until the run ends")
    a = p.parse_args(argv)
    ipv4_only()
    offline = a.cmd == "definition"
    sess = session(offline)
    if a.cmd == "status":
        status(sess)
        return
    pipe = build(sess, offline)
    if a.cmd == "definition":
        print(json.dumps(json.loads(pipe.definition()), indent=2))
    elif a.cmd == "upsert":
        r = pipe.upsert(role_arn=ROLE_ARN, description="Yearly k-means retraining, Netherlands 40 m (AC215 MS3)")
        print(f"pipeline {r['PipelineArn']}")
    elif a.cmd == "start":
        ex = pipe.start(parameters={"Year": a.year} if a.year else {})
        print(f"started {ex.arn}")
        if a.wait:
            while True:
                time.sleep(60)
                d = ex.describe()
                print(time.strftime("%H:%M"), d["PipelineExecutionStatus"], flush=True)
                if d["PipelineExecutionStatus"] not in ("Executing", "Stopping"):
                    break
            status(sess)


if __name__ == "__main__":
    main()
