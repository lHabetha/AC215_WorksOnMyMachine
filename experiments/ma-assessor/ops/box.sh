#!/usr/bin/env bash
# box.sh start | wait | status | stop: your temporary batch server (c6id.16xlarge, about $3.23 an hour, stops itself after 12 h).
# start needs BOX_SUBNET, BOX_SG and BOX_AMI (README.md). stop asks first, and only touches a server with your tag.
# DRY_RUN=1 box.sh start checks your rights and settings without starting anything.
source "$(dirname "$0")/env.sh"
OWNER="ma-$MA_OWNER"; IDF="$MA_HOME/box.id"
state() { aws ec2 describe-instances --instance-ids "$1" --query 'Reservations[0].Instances[0].State.Name' --output text; }
case "${1:-}" in
start)
  : "${BOX_SUBNET:?see README.md}" "${BOX_SG:?see README.md}" "${BOX_AMI:?see README.md}"
  if [ -f "$IDF" ]; then
    s=$(state "$(cat "$IDF")" 2>/dev/null || echo gone)
    case $s in gone|terminated|None) ;; *) echo "you already have $(cat "$IDF") ($s)"; exit 1;; esac
  fi
  dry=(); [ "${DRY_RUN:-0}" = 1 ] && dry=(--dry-run)
  aws ec2 run-instances ${dry[@]+"${dry[@]}"} --image-id "$BOX_AMI" --instance-type c6id.16xlarge \
    --subnet-id "$BOX_SUBNET" --security-group-ids "$BOX_SG" --iam-instance-profile Name=eg-research \
    --instance-initiated-shutdown-behavior terminate --metadata-options HttpTokens=required \
    --block-device-mappings '[{"DeviceName":"/dev/sda1","Ebs":{"VolumeSize":60,"VolumeType":"gp3","DeleteOnTermination":true,"Encrypted":true}}]' \
    --user-data "file://$OPS/userdata.sh" \
    --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=$OWNER-batch},{Key=Owner,Value=$OWNER},{Key=Project,Value=earthgrep}]" \
      "ResourceType=volume,Tags=[{Key=Owner,Value=$OWNER}]" \
    --query 'Instances[0].InstanceId' --output text > "$IDF.new"
  mv "$IDF.new" "$IDF"; echo "started $(cat "$IDF"). Now run: ops/box.sh wait"
  ;;
wait)
  for ((i = 0; i < 60; i++)); do
    if echo 'test -f /nvme/READY && echo BOX_READY' | "$OPS/ssm.sh" -t 30 - 2>/dev/null | grep -qx BOX_READY; then echo ready; exit 0; fi
    sleep 15
  done
  echo "not ready after 15 minutes: look at /var/log/ma-batch.log on the server"; exit 1
  ;;
status) echo "$(cat "$IDF") $(state "$(cat "$IDF")")" ;;
stop)
  ID=$(cat "$IDF")
  T=$(aws ec2 describe-instances --instance-ids "$ID" --query "Reservations[0].Instances[0].Tags[?Key=='Owner'].Value|[0]" --output text)
  [ "$T" = "$OWNER" ] || { echo "refused: $ID belongs to '$T', not $OWNER"; exit 1; }
  read -r -p "Terminate $ID? Everything on its disk is lost. Type its id to go on: " ok
  [ "$ok" = "$ID" ] || { echo "nothing done"; exit 1; }
  aws ec2 terminate-instances --instance-ids "$ID" --query 'TerminatingInstances[0].CurrentState.Name' --output text
  ;;
*) sed -n 2,4p "$0"; exit 1 ;;
esac
