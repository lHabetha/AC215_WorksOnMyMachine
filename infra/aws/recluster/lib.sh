# Shared parts of the recluster steps (sourced by <step>.sh on the data box). Needs AWS_REGION, PREFIX, SRC, COMMIT.
ACCOUNT=094028239533
BUCKET=earthgrep-data-$ACCOUNT-usw2
RC=s3://$BUCKET/history/recluster
log() { echo "$(date -u +%FT%TZ) [rc-${STEP:-?}] $*"; }

wait_for() {   # wait_for S3_KEY [hours]: block until the object exists (a step waits for an earlier one)
  local key=$1 end=$((SECONDS + ${2:-48} * 3600))
  until aws s3 ls "$key" >/dev/null 2>&1; do
    [ $SECONDS -lt $end ] || { log "gave up waiting for $key"; return 1; }
    sleep 300
  done
  log "found $key"
}

code_up() {   # the repo at the runner's commit -> $PREFIX/code.tgz
  local tmp
  tmp=$(mktemp -d)
  tar -czf "$tmp/code.tgz" -C "$SRC" pyproject.toml uv.lock .python-version src infra/aws/recluster
  aws s3 cp --only-show-errors "$tmp/code.tgz" "$PREFIX/code.tgz"
  echo "$COMMIT" | aws s3 cp --only-show-errors - "$PREFIX/COMMIT"
  rm -rf "$tmp"
}

run_vm() {   # run_vm USERDATA_FILE NAME HOURS "TYPES": start an eg-history-build VM, wait for $PREFIX/DONE or FAILED
  local ud=$1 name=$2 hours=$3 types=$4 sg ami tags iid="" type az sn err deadline state line last=""
  sg=$(aws ec2 describe-security-groups --filters Name=group-name,Values=eg-history-build \
    --query 'SecurityGroups[0].GroupId' --output text)
  ami=$(aws ssm get-parameter --name /aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id \
    --query Parameter.Value --output text)
  tags="{Key=Name,Value=$name},{Key=Project,Value=earthgrep},{Key=Role,Value=history-build},{Key=Run,Value=$name}"
  err=$(mktemp)
  for type in $types; do
    for az in us-west-2b us-west-2a us-west-2c; do
      sn=$(aws ec2 describe-subnets --filters Name=availability-zone,Values=$az Name=tag:Name,Values=earthgrep-public \
        --query 'Subnets[0].SubnetId' --output text)
      [ "$sn" != None ] || continue
      if iid=$(aws ec2 run-instances --image-id "$ami" --instance-type "$type" --subnet-id "$sn" \
        --security-group-ids "$sg" --iam-instance-profile Name=eg-history-build \
        --instance-initiated-shutdown-behavior terminate --metadata-options HttpTokens=required,HttpPutResponseHopLimit=2 \
        --block-device-mappings '[{"DeviceName":"/dev/sda1","Ebs":{"VolumeSize":400,"VolumeType":"gp3","Encrypted":true,"DeleteOnTermination":true}}]' \
        --user-data "file://$ud" \
        --tag-specifications "ResourceType=instance,Tags=[$tags]" "ResourceType=volume,Tags=[$tags]" \
        --query 'Instances[0].InstanceId' --output text 2>"$err"); then
        break 2
      fi
      log "$type in $az: $(tail -1 "$err")"
      iid=""
    done
  done
  rm -f "$err"
  [ -n "$iid" ] || { log "no instance type in \"$types\" could start"; return 2; }
  log "VM $iid ($type) $name; watchdog $hours h; results in $PREFIX/"
  echo "$iid $type $(date -u +%FT%TZ)" | aws s3 cp --quiet - "$PREFIX/VM"
  # shellcheck disable=SC2064  # iid is fixed now
  trap "log 'stopped: terminating $iid'; aws ec2 terminate-instances --instance-ids $iid >/dev/null 2>&1" INT TERM
  deadline=$((SECONDS + (hours + 1) * 3600))
  while :; do
    aws s3 ls "$PREFIX/DONE" >/dev/null 2>&1 && break
    if aws s3 ls "$PREFIX/FAILED" >/dev/null 2>&1; then
      log "job failed:"; aws s3 cp --quiet "$PREFIX/FAILED" - || true
      aws ec2 terminate-instances --instance-ids "$iid" >/dev/null 2>&1 || true
      return 1
    fi
    state=$(aws ec2 describe-instances --instance-ids "$iid" --query 'Reservations[0].Instances[0].State.Name' --output text)
    if [ "$state" = terminated ] || [ $SECONDS -gt $deadline ]; then
      sleep 60
      aws s3 ls "$PREFIX/DONE" >/dev/null 2>&1 && break
      log "VM is $state without a result"
      aws ec2 terminate-instances --instance-ids "$iid" >/dev/null 2>&1 || true
      return 1
    fi
    line=$(aws s3 cp --quiet "$PREFIX/out/run.log" - 2>/dev/null | tail -1 || true)
    [ -z "$line" ] || [ "$line" = "$last" ] || { log "progress: $line"; last=$line; }
    sleep 120
  done
  log "VM $iid done"
}

run_vm_retry() {   # run_vm, but retry the start every 15 minutes for up to 12 h (vCPU quota taken by another step)
  local rc tries=0
  while :; do
    run_vm "$@" && return 0
    rc=$?
    [ $rc = 2 ] && [ $tries -lt 48 ] || return $rc
    tries=$((tries + 1))
    sleep 900
  done
}

userdata() {   # userdata BODY OUT: vm-head.sh + BODY with @PREFIX@ @HOURS@ @COMMIT@ @YEAR@ @RC@ @VER@ filled in
  cat "$SRC/infra/aws/recluster/vm-head.sh" "$SRC/infra/aws/recluster/$1" |
    sed -e "s|@PREFIX@|$PREFIX|g" -e "s|@HOURS@|$HOURS|g" -e "s|@COMMIT@|$COMMIT|g" -e "s|@YEAR@|${YEAR:-2025}|g" \
      -e "s|@RC@|$RC|g" -e "s|@VER@|${VER:-v1}|g" >"$2"
}
