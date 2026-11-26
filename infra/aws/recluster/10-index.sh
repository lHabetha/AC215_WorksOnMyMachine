#!/usr/bin/env bash
# Recluster step 10: the new 40 m + 320 m cluster index of all served regions for one year. Runs ON the data box,
# started by runner.sh once go/10-index is on main (its line = this script's arguments):
#   10-index.sh [--year 2025] [--hours 20] [--types "..."] [--version v1] [--regions-from s3://.../regions.parquet]
# --version: the run's prefix <year>-<version> (v2 after v1's wrong regions file). --regions-from: copied to
# <prefix>/regions-old.parquet if that is missing.
# Steps: needs the live build's regions.parquet at s3://<data>/history/recluster/<year>-v1/regions-old.parquet (copied by hand);
# regions-old.parquet; code at the runner's commit -> code.tgz there; start one eg-history-build VM (role may read
# index/ and write history/ only; shutdown = terminate) with vm-index.sh as user data; wait for DONE/FAILED and print
# progress. Writes only under history/recluster/. Idempotent: a finished run (DONE) is not started again.
set -euo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
ACCOUNT=094028239533
BUCKET=earthgrep-data-$ACCOUNT-usw2
AZ=us-west-2b
SRC=${RC_SRC:-$(cd "$(dirname "$0")/../../.." && pwd)}
COMMIT=${RC_COMMIT:-unknown}
YEAR=2025 HOURS=20 TYPES="i4i.32xlarge i7ie.24xlarge i4i.16xlarge" VER=v1 FROM=""
while [ $# -gt 0 ]; do
  case $1 in
    --year) YEAR=$2; shift ;;
    --hours) HOURS=$2; shift ;;
    --types) TYPES=$2; shift ;;
    --version) VER=$2; shift ;;
    --regions-from) FROM=$2; shift ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done
PREFIX=s3://$BUCKET/history/recluster/$YEAR-$VER
log() { echo "$(date -u +%FT%TZ) [rc-${STEP:-10-index}] $*"; }
exec 9>/run/eg-rc-${STEP:-10-index}.lock
flock -n 9 || { log "already running"; exit 1; }

if aws s3 ls "$PREFIX/DONE" >/dev/null 2>&1; then log "already done: $PREFIX"; exit 0; fi
aws s3 rm --quiet "$PREFIX/FAILED" 2>/dev/null || true   # a retry (needs s3:DeleteObject; harmless without)

# --- inputs ---------------------------------------------------------------------------------------------------------
# The live build's regions file: s3://<test>/worldtest/regions.parquet (26 Oct), copied by hand into $PREFIX on 26 Nov
# (the data box may read only worldbuild/ in the test bucket).
TMPR=$(mktemp)
if [ -n "$FROM" ] && ! aws s3 ls "$PREFIX/regions-old.parquet" >/dev/null 2>&1; then
  # Down and up again: an S3-to-S3 copy also reads the object's tags, which the data box role may not.
  aws s3 cp --only-show-errors "$FROM" "$TMPR" && aws s3 cp --only-show-errors "$TMPR" "$PREFIX/regions-old.parquet" &&
    log "regions-old.parquet <- $FROM"
  rm -f "$TMPR"
fi
for i in $(seq 72); do   # up to 6 h, so the step can be merged before the copy
  aws s3 ls "$PREFIX/regions-old.parquet" >/dev/null 2>&1 && break
  [ "$i" = 1 ] && log "waiting for $PREFIX/regions-old.parquet"
  [ "$i" = 72 ] && { log "no $PREFIX/regions-old.parquet after 6 h"; exit 1; }
  sleep 300
done
TMP=$(mktemp -d)
tar -czf "$TMP/code.tgz" -C "$SRC" pyproject.toml uv.lock .python-version src infra/aws/recluster
aws s3 cp --only-show-errors "$TMP/code.tgz" "$PREFIX/code.tgz"
echo "$COMMIT" | aws s3 cp --only-show-errors - "$PREFIX/COMMIT"

# --- the VM (as history/history-vm.sh) ------------------------------------------------------------------------------
SG=$(aws ec2 describe-security-groups --filters Name=group-name,Values=eg-history-build \
  --query 'SecurityGroups[0].GroupId' --output text)
AMI=$(aws ssm get-parameter --name /aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id \
  --query Parameter.Value --output text)
sed -e "s|@PREFIX@|$PREFIX|g" -e "s|@HOURS@|$HOURS|g" -e "s|@YEAR@|$YEAR|g" -e "s|@COMMIT@|$COMMIT|g" \
  "$SRC/infra/aws/recluster/vm-index.sh" >"$TMP/userdata"
TAGS="{Key=Name,Value=eg-recluster-index},{Key=Project,Value=earthgrep},{Key=Role,Value=history-build},{Key=Run,Value=recluster-$YEAR-$VER}"
IID="" TYPE=""
for TYPE in $TYPES; do
  for az in $AZ us-west-2a us-west-2c; do
    sn=$(aws ec2 describe-subnets --filters Name=availability-zone,Values=$az Name=tag:Name,Values=earthgrep-public \
      --query 'Subnets[0].SubnetId' --output text)
    [ "$sn" != None ] || continue
    if IID=$(aws ec2 run-instances --image-id "$AMI" --instance-type "$TYPE" --subnet-id "$sn" \
      --security-group-ids "$SG" --iam-instance-profile Name=eg-history-build \
      --instance-initiated-shutdown-behavior terminate --metadata-options HttpTokens=required,HttpPutResponseHopLimit=2 \
      --block-device-mappings '[{"DeviceName":"/dev/sda1","Ebs":{"VolumeSize":400,"VolumeType":"gp3","Encrypted":true,"DeleteOnTermination":true}}]' \
      --user-data "file://$TMP/userdata" \
      --tag-specifications "ResourceType=instance,Tags=[$TAGS]" "ResourceType=volume,Tags=[$TAGS]" \
      --query 'Instances[0].InstanceId' --output text 2>"$TMP/err"); then
      break 2
    fi
    log "$TYPE in $az: $(tail -1 "$TMP/err")"
    IID=""
  done
done
rm -rf "$TMP"
[ -n "$IID" ] || { log "no instance type in \"$TYPES\" could start"; exit 1; }
log "VM $IID ($TYPE) for recluster $YEAR; watchdog $HOURS h; results in $PREFIX/"
echo "$IID $TYPE $(date -u +%FT%TZ)" | aws s3 cp --quiet - "$PREFIX/VM"
stop_vm() { aws ec2 terminate-instances --instance-ids "$IID" >/dev/null 2>&1 || true; }
trap 'log "stopped: terminating $IID"; stop_vm' INT TERM

deadline=$((SECONDS + (HOURS + 1) * 3600))
last=""
while :; do
  if aws s3 ls "$PREFIX/DONE" >/dev/null 2>&1; then break; fi
  if aws s3 ls "$PREFIX/FAILED" >/dev/null 2>&1; then
    log "job failed:"; aws s3 cp --quiet "$PREFIX/FAILED" - || true; stop_vm; exit 1
  fi
  state=$(aws ec2 describe-instances --instance-ids "$IID" --query 'Reservations[0].Instances[0].State.Name' --output text)
  if [ "$state" = terminated ] || [ $SECONDS -gt $deadline ]; then
    sleep 60
    aws s3 ls "$PREFIX/DONE" >/dev/null 2>&1 && break
    log "VM is $state without a result"; stop_vm; exit 1
  fi
  line=$(aws s3 cp --quiet "$PREFIX/out/run.log" - 2>/dev/null | tail -1 || true)
  [ -z "$line" ] || [ "$line" = "$last" ] || { log "progress: $line"; last=$line; }
  sleep 120
done
log "done: $(aws s3 ls "$PREFIX/done/" | awk '{print $4}' | tr '\n' ' ')"
aws s3 cp --quiet "$PREFIX/out/verify-l40.json" - 2>/dev/null | head -c 3000 || true
