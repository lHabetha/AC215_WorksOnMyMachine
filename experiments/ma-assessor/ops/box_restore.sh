#!/usr/bin/env bash
# box_restore.sh: bring back on a new server everything a build or new check sheets need (about 45 minutes in the background):
# parcels, records, outlines, offset map, photo index, the photos (1.4 TB after decoding), the photo packs and model weights.
# It is done when /nvme/RESTORED exists. Check /nvme/restore.log and /nvme/sync.log: they must hold no FAIL line.
source "$(dirname "$0")/env.sh"
"$OPS/push.sh"
T=$(mktemp); cat > "$T" <<X
set -e
cat > /nvme/restore.sh <<'R'
set -euo pipefail
export AWS_REGION=us-west-2 AWS_DEFAULT_REGION=us-west-2 AWS_MAX_ATTEMPTS=10  # without these, some downloads fail at random
mkdir -p /nvme/base /nvme/out/allpk /nvme/pair /nvme/fine /nvme/raw /nvme/mlw && cd /nvme
aws s3 cp --only-show-errors --recursive $INPUTS/base-v1/ base/
aws s3 cp --only-show-errors $INPUTS/final-v1/shift_field.npz base/
aws s3 cp --only-show-errors $INPUTS/final-v1/photos-all.jsonl.gz - | gunzip > out/photos-all.jsonl
aws s3 cp --only-show-errors $INPUTS/final-v1/tiles.txt tiles.txt
aws s3 cp --only-show-errors --recursive $INPUTS/ml-weights-v1/ mlw/ && (cd mlw && sha256sum -c SHA256SUMS)
get() { d=/nvme/raw/\$(basename "\$(dirname "\$1")"); mkdir -p "\$d"; for i in 1 2 3; do aws s3 cp --only-show-errors "s3://$BUCKET/\$1" "\$d/" && return 0; sleep 5; done; echo "FAIL \$1"; }
export -f get
xargs -a tiles.txt -P 32 -I{} bash -c 'get {}' > sync.log 2>&1
! grep FAIL sync.log
aws s3 cp --only-show-errors s3://$BUCKET/massgis/raw/coq2025_jp2/COQ2025INDEX_POLY.zip raw/
(cd code && W=30 ../env/bin/python prep_tiles.py && ../env/bin/python prep_fine.py)
aws s3 cp --only-show-errors --recursive $INPUTS/photos-v1/ out/allpk/
touch /nvme/RESTORED
R
cd /nvme
setsid nohup bash restore.sh > restore.log 2>&1 < /dev/null &
sleep 2; echo STARTED
X
"$OPS/ssm.sh" -t 60 "$T"; rm -f "$T"
