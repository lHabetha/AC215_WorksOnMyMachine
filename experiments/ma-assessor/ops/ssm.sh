#!/usr/bin/env bash
# ssm.sh [-t seconds] <script file | ->: run a bash script as `ubuntu` on your server (through AWS Session Manager) and
# print its output. Start long jobs detached (setsid nohup ... < /dev/null > log 2>&1 &): a timeout here kills the rest.
source "$(dirname "$0")/env.sh"
T=120; [ "${1:-}" = -t ] && { T=$2; shift 2; }
ID=$(cat "$MA_HOME/box.id")
B64=$(cat "${1:--}" | gzip -c | base64 | tr -d '\n')
P=$("$MA_PY" -c 'import json,sys;print(json.dumps({"commands":["echo "+sys.argv[1]+" | base64 -d | gunzip | sudo -u ubuntu -H bash -s"],"executionTimeout":[sys.argv[2]]}))' "$B64" "$T")
C=$(aws ssm send-command --document-name AWS-RunShellScript --instance-ids "$ID" --parameters "$P" --query Command.CommandId --output text)
S=Pending
for ((i = 0; i < T / 2 + 10; i++)); do
  S=$(aws ssm get-command-invocation --command-id "$C" --instance-id "$ID" --query Status --output text 2>/dev/null || echo Pending)
  case $S in Pending|InProgress|Delayed) sleep 2 ;; *) break ;; esac
done
echo "[$S]"
aws ssm get-command-invocation --command-id "$C" --instance-id "$ID" --query '[StandardOutputContent,StandardErrorContent]' --output text
[ "$S" = Success ]
