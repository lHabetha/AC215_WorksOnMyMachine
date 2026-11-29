#!/usr/bin/env bash
# publish.sh <release>: copy a built release to massgis/assessor/<release>/, where the app can read it. It refuses a name
# that is already there. To switch dev to it, change EARTHGREP_ASSESSOR_S3 in infra/aws/app/dev.env in a PR.
source "$(dirname "$0")/env.sh"
R=$1
[[ "$R" =~ ^ma-[0-9]{8}[a-z0-9]{1,8}$ ]] || { echo "release name like ma-20261201nic1"; exit 1; }
n=$(aws s3api list-objects-v2 --bucket "$BUCKET" --prefix "massgis/assessor/$R/" --query 'length(Contents || `[]`)' --output text)
[ "$n" = 0 ] || { echo "refused: massgis/assessor/$R/ exists ($n files)"; exit 1; }
for f in assessor.sqlite manifest.json; do aws s3 ls "$WORK/releases/$R/$f" > /dev/null || { echo "missing $WORK/releases/$R/$f"; exit 1; }; done
for f in assessor.sqlite manifest.json; do aws s3 cp --only-show-errors "$WORK/releases/$R/$f" "s3://$BUCKET/massgis/assessor/$R/$f"; done
aws s3 ls "s3://$BUCKET/massgis/assessor/$R/"
