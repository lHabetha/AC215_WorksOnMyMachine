#!/usr/bin/env bash
# Read-only chat report for a cloud thread (from the ops runner or a laptop), at most 36 lines, so it fits the
# 40-line tail that GET /api/v1/ops/status shows:
#   infra/aws/ops/chat-report.sh <dev|app> timings <word> [word ...]   messages with all words, last 30 days, newest
#        first: when (ET), who (email name part), seconds to the answer, cost, kind, then per tool: count and seconds
#   infra/aws/ops/chat-report.sh <dev|app> new <days> [page]            every message of the accounts made in the last
#        <days> days, oldest first, 34 per page: the answer kind and the tools the agent called for it
# Runs psql in a throwaway postgres:16 container on ONE App VM through SSM, as confirm-email.sh does (the data box may
# only send commands to App VMs). SELECT only. Prints no secret, no password hash, only the name part of emails.
set -euo pipefail
usage() { echo "usage: chat-report.sh dev|app timings WORD... | new DAYS [PAGE]" >&2; exit 2; }
STACK=${1:-}; MODE=${2:-}
case $STACK in app | dev) ;; *) usage ;; esac
shift 2 || usage
ET="AT TIME ZONE 'America/New_York'"
ONE_LINE="regexp_replace(%s, '\\s+', ' ', 'g')"
# shellcheck disable=SC2059
userline=$(printf "$ONE_LINE" "u.text")
# shellcheck disable=SC2059
msgline=$(printf "$ONE_LINE" "m.text")
case $MODE in
  timings)
    [ $# -ge 1 ] && [ $# -le 4 ] || usage
    WHERE=""
    for w in "$@"; do
      [[ $w =~ ^[A-Za-z0-9]{2,30}$ ]] || { echo "words: letters and digits only" >&2; exit 2; }
      WHERE="$WHERE AND u.text ILIKE '%$w%'"
    done
    SQL="SELECT to_char(u.created_at $ET, 'MM-DD HH24:MI') || ' ' || split_part(us.email, '@', 1) || ' '
  || coalesce(round(extract(epoch FROM a.finished_at - u.created_at))::text, '?') || 's \$'
  || coalesce(round(a.cost_usd, 2)::text, '?') || ' ' || coalesce(a.kind, a.status, '-') || ' | '
  || coalesce((SELECT string_agg(n || 'x' || c || '=' || s || 's', ' ' ORDER BY s DESC) FROM (
       SELECT CASE WHEN st.kind = 'model_call' THEN 'model' ELSE st.name END AS n, count(*) AS c,
              round(sum(coalesce(st.ms, 0)) / 1000.0) AS s
       FROM agent_steps st WHERE st.job_id = u.job_id GROUP BY 1) t), 'no steps')
  || ' | ' || left($userline, 80)
FROM messages u JOIN chats ch ON ch.id = u.chat_id JOIN users us ON us.id = ch.user_id
LEFT JOIN messages a ON a.job_id = u.job_id AND a.role = 'agent'
WHERE u.role = 'user' AND u.created_at > now() - interval '30 days' $WHERE
ORDER BY u.created_at DESC LIMIT 34;"
    ;;
  new)
    DAYS=${1:-}; PAGE=${2:-1}
    [[ $DAYS =~ ^[0-9]{1,2}$ && $PAGE =~ ^[1-9]$ ]] || usage
    SQL="SELECT split_part(us.email, '@', 1) || ' made ' || to_char(us.created_at $ET, 'MM-DD HH24:MI')
  || ', chats ' || (SELECT count(*) FROM chats c WHERE c.user_id = us.id)
  || ', messages ' || (SELECT count(*) FROM messages m JOIN chats c ON c.id = m.chat_id
                       WHERE c.user_id = us.id AND m.role = 'user')
FROM users us WHERE us.created_at > now() - interval '$DAYS days' ORDER BY us.created_at;
SELECT line FROM (
  SELECT us.created_at AS k1, ch.created_at AS k2, m.created_at AS k3, m.role AS k4,
    to_char(m.created_at $ET, 'MM-DD HH24:MI:SS') || ' ' || split_part(us.email, '@', 1) || ' '
    || CASE WHEN m.role = 'agent' THEN 'AGENT ' || coalesce(m.kind, m.status) || coalesce(' ' || m.reason_code, '')
         || ' ' || coalesce(round(extract(epoch FROM m.finished_at - m.created_at))::text, '?') || 's tools:'
         || coalesce((SELECT string_agg(st.name, ',' ORDER BY st.seq) FROM agent_steps st
                      WHERE st.job_id = m.job_id AND st.kind <> 'model_call'), 'none')
       ELSE 'USER' END
    || ' | ' || left($msgline, 170) AS line
  FROM users us JOIN chats ch ON ch.user_id = us.id JOIN messages m ON m.chat_id = ch.id
  WHERE us.created_at > now() - interval '$DAYS days'
) x ORDER BY k1, k2, k3, k4 DESC OFFSET $(((PAGE - 1) * 34)) LIMIT 34;"
    ;;
  *) usage ;;
esac
# EG_CHAT_REPORT_SQL=1: print the SQL and stop (the local test runs it on a scratch Postgres)
[ -z "${EG_CHAT_REPORT_SQL:-}" ] || { printf 'BEGIN READ ONLY;\n%s\nROLLBACK;\n' "$SQL"; exit 0; }

export AWS_PROFILE=${AWS_PROFILE:-earthgrep-mgmt} AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
aws() { command aws --cli-connect-timeout 2 "$@"; }   # IPv6 to AWS is black-holed on Linus's Mac network
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
[ "$ACCOUNT" = 094028239533 ] || { echo "refusing: profile $AWS_PROFILE is account $ACCOUNT" >&2; exit 1; }
id=$(aws ec2 describe-instances --filters Name=tag:Role,Values=earthgrep-app-vm Name=instance-state-name,Values=running \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)
[ -n "$id" ] && [ "$id" != None ] || { echo "no running App VM (tag Role=earthgrep-app-vm)" >&2; exit 1; }

# The SQL travels base64-encoded, so no quoting survives into the remote shell. A read-only transaction guards it.
SQL_B64=$(printf 'BEGIN READ ONLY;\n%s\nROLLBACK;\n' "$SQL" | base64 | tr -d '\n')
read -r -d '' REMOTE <<VM || true
set -eu
. /opt/earthgrep/vm.env
PGPASSWORD=\$(aws secretsmanager get-secret-value --region "\$AWS_REGION" --secret-id earthgrep/shared/POSTGRES_ADMIN_PASSWORD --query SecretString --output text)
export PGPASSWORD
echo $SQL_B64 | base64 -d | docker run --rm -i --network host -e PGPASSWORD postgres:16 psql -qXtA -v ON_ERROR_STOP=1 \
  -h "\$EG_DATA_HOST" -U postgres -d earthgrep_$STACK
VM

cmd=$(aws ssm send-command --document-name AWS-RunShellScript --instance-ids "$id" --comment "chat report ($STACK)" \
  --parameters "$(python3 -c 'import json,sys; print(json.dumps({"commands": [sys.argv[1]]}))' "$REMOTE")" \
  --query Command.CommandId --output text)
status=0
aws ssm wait command-executed --command-id "$cmd" --instance-id "$id" 2>/dev/null || status=1
aws ssm get-command-invocation --command-id "$cmd" --instance-id "$id" \
  --query '[Status, StandardOutputContent, StandardErrorContent]' --output text
exit $status
