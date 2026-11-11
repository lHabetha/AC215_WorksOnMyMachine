#!/usr/bin/env bash
# Runs pipeline.py under the SageMaker SDK v2, which does not install on the workspace's Python 3.14:
#   infra/aws/pipeline/sdk.sh upsert | start [--year 2024] [--wait] | status | definition
# botocore[crt] is needed by the `aws login` credentials (botocore's login provider). The SDK's own files raise
# SyntaxWarnings on Python 3.12 when first compiled; they are noise, so they are hidden.
set -euo pipefail
cd "$(dirname "$0")/../../.."
extra=()
if [ "${1:-}" = definition ]; then extra=(--with moto); fi   # moto fakes S3, so no login is needed
PYTHONWARNINGS=ignore::SyntaxWarning exec uv run --no-project --python 3.12 \
  --with sagemaker==2.257.7 --with "botocore[crt]" "${extra[@]}" python infra/aws/pipeline/pipeline.py "$@"
