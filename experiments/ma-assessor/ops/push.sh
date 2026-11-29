#!/usr/bin/env bash
# push.sh: send this checkout's pipeline code to your server (through a new S3 folder each time, nothing is overwritten)
source "$(dirname "$0")/env.sh"
P="$WORK/code/$STAMP"
aws s3 cp --only-show-errors --recursive --exclude '*' --include '*.py' --include '*.json' --exclude 'eval/results/*' --exclude 'ml/results/*' "$CODE" "$P/pipeline/"
aws s3 cp --only-show-errors --recursive --exclude '*' --include 'earthgrep/*.py' --include 'earthgrep/assessor/*.py' "$CODE/../../src/common" "$P/common/"
echo "test -f /nvme/READY || { echo 'the server is still installing: run ops/box.sh wait'; exit 1; }; mkdir -p /nvme/code /nvme/common && aws s3 cp --only-show-errors --recursive $P/pipeline/ /nvme/code/ && aws s3 cp --only-show-errors --recursive $P/common/ /nvme/common/ && ls /nvme/code/assemble.py" | "$OPS/ssm.sh" -t 120 -
