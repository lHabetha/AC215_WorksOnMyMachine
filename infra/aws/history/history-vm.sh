#!/usr/bin/env bash
# Run one change-store job on a temporary build VM. Runs ON the data box as root, with its instance role:
#   infra/aws/ops/run.sh infra/aws/history/history-vm.sh share [options] [-- job args]   start (unit eg-job-history-vm)
#   infra/aws/ops/run.sh status history-vm                                                progress, then the result
# Jobs (python -m earthgrep_search.history <job>):
#   share   storage test (phase 1): default 64 vCPU / 512 GB with fast network, watchdog 3 h
#   build   the change store (phase 2): default 128 vCPU / 1 TB / 30 TB NVMe (i4i.32xlarge), watchdog 14 h; the store is
#           uploaded to s3://<data>/history/build/<run>/store/
# Options:
#   --ref REF       repo commit/branch the VM runs (default origin/main)
#   --types "A B"   instance types to try in order
#   --hours N       watchdog: the VM terminates itself after N hours whatever happens
#   -- ARGS         passed to the job after `s3://<data bucket> --out <dir>`
#
# Steps: repo at REF -> code.tgz to s3://<data>/history/<job>/<run>/ -> start eg-history-build (Ubuntu, role
# eg-history-build, shutdown = terminate) -> wait for DONE/FAILED there (the VM uploads out/ every 2 minutes) ->
# print the result. On failure or timeout it terminates the VM. Results stay in s3://<data>/history/<job>/<run>/out/.
set -euo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
WORK=/opt/earthgrep/history
REPO_URL=git@github.com:lHabetha/AC215_WorksOnMyMachine.git
ACCOUNT=094028239533
BUCKET=earthgrep-data-$ACCOUNT-usw2
AZ=us-west-2b
log() { echo "$(date -u +%FT%TZ) [history-vm] $*"; }

JOB=${1:?usage: history-vm.sh <job> [--ref REF] [--types "A B"] [--hours N] [-- job args]}
shift
case $JOB in
  share) TYPES="r6in.16xlarge r7i.16xlarge r6i.16xlarge m7i.32xlarge" HOURS=3 ;;
  build) TYPES="i4i.32xlarge i7ie.24xlarge i4i.16xlarge" HOURS=14 ;;   # NVMe for the selected rows and the store
  *) echo "unknown job $JOB" >&2; exit 2 ;;
esac
REF=origin/main ARGS=""
while [ $# -gt 0 ]; do
  case $1 in
    --ref) REF=$2; shift ;;
    --types) TYPES=$2; shift ;;
    --hours) HOURS=$2; shift ;;
    --) shift; ARGS="$*"; break ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done

exec 9>/run/eg-history-vm.lock
flock -n 9 || { log "another history job is running"; exit 1; }

# --- the repo at REF (deploy key, as osm-rebuild.sh) ------------------------------------------------------------------
command -v git >/dev/null || dnf install -y -q git >/dev/null
if [ ! -f /root/.ssh/earthgrep_deploy ]; then
  install -d -m 700 /root/.ssh
  aws secretsmanager get-secret-value --secret-id earthgrep/shared/GITHUB_DEPLOY_KEY_B64 --query SecretString \
    --output text | base64 -d >/root/.ssh/earthgrep_deploy
  chmod 600 /root/.ssh/earthgrep_deploy
fi
grep -q earthgrep_deploy /root/.ssh/config 2>/dev/null ||
  printf 'Host github.com\n  IdentityFile /root/.ssh/earthgrep_deploy\n  IdentitiesOnly yes\n' >>/root/.ssh/config
grep -q '^github.com ssh-ed25519' /root/.ssh/known_hosts 2>/dev/null ||
  echo 'github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl' >>/root/.ssh/known_hosts
mkdir -p "$WORK"
[ -d "$WORK/repo/.git" ] || git clone -q "$REPO_URL" "$WORK/repo"
R=$WORK/repo
git -C "$R" fetch -q --force origin '+refs/heads/*:refs/remotes/origin/*'
git -C "$R" checkout -q --detach "$REF"
COMMIT=$(git -C "$R" rev-parse HEAD)
log "repo at $REF = ${COMMIT:0:7} $(git -C "$R" log -1 --format=%s)"

RUN=$(date -u +%Y%m%dT%H%M%SZ)
PREFIX=s3://$BUCKET/history/$JOB/$RUN
TMP=$(mktemp -d)
git -C "$R" archive --format=tar.gz -o "$TMP/code.tgz" HEAD pyproject.toml uv.lock .python-version src infra/aws/history
aws s3 cp --only-show-errors "$TMP/code.tgz" "$PREFIX/code.tgz"
echo "$COMMIT" | aws s3 cp --only-show-errors - "$PREFIX/COMMIT"

# --- the VM -------------------------------------------------------------------------------------------------------------
SUBNET=$(aws ec2 describe-subnets --filters Name=availability-zone,Values=$AZ Name=tag:Name,Values=earthgrep-public \
  --query 'Subnets[0].SubnetId' --output text)
SG=$(aws ec2 describe-security-groups --filters Name=group-name,Values=eg-history-build \
  --query 'SecurityGroups[0].GroupId' --output text)
[ "$SG" != None ] || { log "no security group eg-history-build: run the Pulumi step first (README.md)"; exit 1; }
AMI=$(aws ssm get-parameter --name /aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id \
  --query Parameter.Value --output text)
sed -e "s|@PREFIX@|$PREFIX|g" -e "s|@BUCKET@|$BUCKET|g" -e "s|@JOB@|$JOB|g" -e "s|@HOURS@|$HOURS|g" \
  -e "s|@ARGS@|$ARGS|g" "$R/infra/aws/history/vm.sh" >"$TMP/userdata"
TAGS="{Key=Name,Value=eg-history-build},{Key=Project,Value=earthgrep},{Key=Role,Value=history-build},{Key=Run,Value=$JOB-$RUN}"
IID=""
for TYPE in $TYPES; do
  if IID=$(aws ec2 run-instances --image-id "$AMI" --instance-type "$TYPE" --subnet-id "$SUBNET" \
    --security-group-ids "$SG" --iam-instance-profile Name=eg-history-build \
    --instance-initiated-shutdown-behavior terminate --metadata-options HttpTokens=required,HttpPutResponseHopLimit=2 \
    --block-device-mappings '[{"DeviceName":"/dev/sda1","Ebs":{"VolumeSize":100,"VolumeType":"gp3","Encrypted":true,"DeleteOnTermination":true}}]' \
    --user-data "file://$TMP/userdata" \
    --tag-specifications "ResourceType=instance,Tags=[$TAGS]" "ResourceType=volume,Tags=[$TAGS]" \
    --query 'Instances[0].InstanceId' --output text 2>"$TMP/err"); then
    break
  fi
  log "$TYPE: $(tail -1 "$TMP/err")"
  IID=""
done
rm -rf "$TMP"
[ -n "$IID" ] || { log "no instance type in \"$TYPES\" could start"; exit 1; }
log "VM $IID ($TYPE) for $JOB run $RUN; watchdog $HOURS h; results in $PREFIX/out/"

stop_vm() { aws ec2 terminate-instances --instance-ids "$IID" >/dev/null 2>&1 || true; }
trap 'log "stopped: terminating $IID"; stop_vm' INT TERM

# --- wait ---------------------------------------------------------------------------------------------------------------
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
  line=$(aws s3 cp --quiet "$PREFIX/out/run.log" - 2>/dev/null | grep -E '"(share|build|region|select|train|assign|radius) |sel: |copying back' |
    tail -1 || true)
  [ -z "$line" ] || [ "$line" = "$last" ] || { log "progress: $line"; last=$line; }
  sleep 60
done
log "done; result ($PREFIX/out/summary.md):"
if [ "$JOB" = share ]; then
  aws s3 cp --quiet "$PREFIX/out/summary.md" - | sed -n '1,16p'
else
  aws s3 cp --quiet "$PREFIX/out/summary.json" -
fi
