#!/usr/bin/env bash
# From the Mac: Grafana on the data box behind https://ops.earthgrep.com (Cloudflare Access). Never prints secrets.
#   aws login --profile earthgrep-mgmt          # separately first: `aws login` swallows the rest of a paste
#   infra/aws/monitoring/scripts/deploy-ops.sh <admin email>[,<admin email>...] [--replace]
# Before: the Access application for ops.earthgrep.com and the tunnel route exist (infra/aws/monitoring/ops.md).
# The Access team domain and the application's AUD tag are read from Access's login redirect; set
# MONITOR_ACCESS_TEAM / MONITOR_ACCESS_AUD to skip that. What it does:
#   1. Pulumi project earthgrep-monitoring, targeted: the security group rule data-3300-from-app and the fleet's
#      CloudWatch agent (SSM parameter + daily SSM association + CloudWatchAgentServerPolicy on the VM roles)
#   2. builds the checksum-verified bundle (scripts/bundle.py) and uploads it to the ops bucket
#   3. runs scripts/deploy_host.sh on eg-data through SSM Run Command (no SSH) and prints its result
# Nothing on the App VMs, the app/dev stacks or their databases changes. --replace stops an earlier monitoring
# deployment on the data box first (its Grafana volume is kept).
set -euo pipefail
cd "$(dirname "$0")/../../../.."
source infra/aws/common.sh
OPS_HOST=ops.earthgrep.com
DATA_ID=i-020e2d328aaa680f5   # eg-data; also in stack/Pulumi.prod.yaml and the dashboards' host panels
OPS_BUCKET=earthgrep-ops-$ACCOUNT-usw2
# Targeted: only these resources of the monitoring project (security group rule; fleet CloudWatch agent).
P='urn:pulumi:prod::earthgrep-monitoring'
TARGETS=(
  "$P::aws:vpc/securityGroupIngressRule:SecurityGroupIngressRule::data-3300-from-app"
  "$P::aws:ssm/parameter:Parameter::eg-cloudwatch-agent-config"
  "$P::aws:ssm/association:Association::eg-cloudwatch-agent"
  "$P::aws:iam/rolePolicy:RolePolicy::eg-monitoring-read"   # collector: + ec2:DescribeInstanceTypes
)
for role in eg-lab-luka eg-research eg-history-build eg-osm-build; do  # = monitoringAgentRoles (core roles: main stack)
  TARGETS+=("$P::aws:iam/rolePolicyAttachment:RolePolicyAttachment::$role-cloudwatch-agent")
done

admins=${1:?usage: deploy-ops.sh <admin email>[,<admin email>...] [--replace]}
replace=0
[ "${2:-}" = --replace ] && replace=1
email='[^[:space:],@]+@[^[:space:],@]+\.[^[:space:],@]+'
[[ "$admins" =~ ^$email(,$email)*$ ]] || { echo "admin emails: comma-separated, no spaces" >&2; exit 2; }
[ -z "$(git status --porcelain -- infra/aws/monitoring infra/aws/monitoring.py)" ] ||
  { echo "refusing: uncommitted changes under infra/aws/monitoring (the bundle must match a commit)" >&2; exit 1; }

team=${MONITOR_ACCESS_TEAM:-} aud=${MONITOR_ACCESS_AUD:-}
if [ -z "$team" ] || [ -z "$aud" ]; then
  # Unauthenticated requests get a redirect to https://<team>.cloudflareaccess.com/cdn-cgi/access/login/<host>?kid=<AUD>
  location=$(curl -4 -sS -o /dev/null -w '%{redirect_url}' --max-time 15 "https://$OPS_HOST/" || true)
  team=${team:-$(sed -nE 's#^https://([a-z0-9-]+\.cloudflareaccess\.com)/.*#\1#p' <<<"$location")}
  aud=${aud:-$(sed -nE 's#.*[?&]kid=([0-9a-f]{64}).*#\1#p' <<<"$location")}
fi
[[ "$team" =~ ^[a-z0-9-]+\.cloudflareaccess\.com$ && "$aud" =~ ^[0-9a-f]{64}$ ]] || {
  echo "https://$OPS_HOST is not behind Cloudflare Access yet (redirect: ${location:-none})." >&2
  echo "Do steps 1-2 of infra/aws/monitoring/ops.md first, or set MONITOR_ACCESS_TEAM and MONITOR_ACCESS_AUD." >&2
  exit 1
}
echo "Access: team $team, AUD ${aud:0:8}..."

running=$(aws ec2 describe-instances --instance-ids "$DATA_ID" --query 'Reservations[].Instances[].State.Name' --output text)
[ "$running" = running ] || { echo "eg-data ($DATA_ID) is $running" >&2; exit 1; }

echo "== 1/3 security group rule + CloudWatch agent on every VM (targeted Pulumi)"
uv sync -q --project infra/aws --frozen   # the monitoring project runs on infra/aws/.venv
pulumi login "$PULUMI_BACKEND_URL" >/dev/null
target_args=()
for urn in "${TARGETS[@]}"; do target_args+=(--target "$urn"); done
(cd infra/aws/monitoring/stack && pulumi stack select prod && pulumi up --yes "${target_args[@]}")

echo "== 2/3 bundle"
receipt=$(uv run -q --no-project --python 3.14 python infra/aws/monitoring/scripts/bundle.py \
  --available-environments dev --instance-id "$DATA_ID" | tail -n 1)
field() { uv run -q --no-project --python 3.14 python -c 'import json,sys; print(json.loads(sys.argv[1])[sys.argv[2]])' "$receipt" "$1"; }
bundle=$(field path) sha=$(field sha256)
name=$(basename "$bundle")
version=$(aws s3api put-object --bucket "$OPS_BUCKET" --key "logs/data/monitoring-deploy/$name" --body "$bundle" \
  --query VersionId --output text)
[ -n "$version" ] && [ "$version" != None ] && [ "$version" != null ] || { echo "upload has no S3 version" >&2; exit 1; }
echo "$name ($sha)"

echo "== 3/3 deploy on eg-data (builds the collector image: a few minutes)"
script=$(base64 <infra/aws/monitoring/scripts/deploy_host.sh | tr -d '\n')
remote="set -euo pipefail
export MONITOR_OPS_HOSTNAME=$OPS_HOST MONITOR_ACCESS_TEAM=$team MONITOR_ACCESS_AUD=$aud MONITOR_ADMIN_EMAILS=$admins
if [ $replace = 1 ]; then  # the host has no compose plugin outside a release; containers only, volumes stay
  ids=\$(docker ps -aq --filter label=com.docker.compose.project=earthgrep-monitoring); [ -z \"\$ids\" ] || docker rm -f \$ids
fi
echo $script | base64 -d >/root/eg-monitoring-deploy.sh
bash /root/eg-monitoring-deploy.sh $name $version $sha"
params=$(mktemp)
trap 'rm -f "$params"' EXIT
uv run -q --no-project --python 3.14 python -c \
  'import json,sys; print(json.dumps({"commands": [sys.argv[1]], "executionTimeout": ["1800"]}))' "$remote" >"$params"
cmd=$(aws ssm send-command --document-name AWS-RunShellScript --instance-ids "$DATA_ID" --comment "monitoring $name" \
  --timeout-seconds 1800 --parameters "file://$params" --query Command.CommandId --output text)
status=Pending
while [[ "$status" =~ ^(Pending|InProgress|Delayed)$ ]]; do
  sleep 10
  status=$(aws ssm get-command-invocation --command-id "$cmd" --instance-id "$DATA_ID" --query Status --output text \
    2>/dev/null || echo Pending)
  printf '.'
done
echo
aws ssm get-command-invocation --command-id "$cmd" --instance-id "$DATA_ID" \
  --query '[StandardOutputContent, StandardErrorContent]' --output text | tail -n 40
echo "status: $status"
[ "$status" = Success ] || exit 1
echo "Done. Open https://$OPS_HOST (sign in with an allowed email)."
