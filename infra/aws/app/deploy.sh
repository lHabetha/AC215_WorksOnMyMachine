#!/usr/bin/env bash
# Deploy to the AWS App VMs from a laptop. Runs infra/aws/app/vm/deploy-stack.sh on EVERY App VM through SSM Run
# Command (no SSH, no open ports), so both VMs always serve the same commit.
#   infra/aws/app/deploy.sh dev [ref]   dev.earthgrep.com <- ref (default: origin/main), resolved once here
#   infra/aws/app/deploy.sh release     app.earthgrep.com <- exactly the commit dev runs (must match on all VMs),
#                                       tagged vYYYY.MM.DD[.n] (pushed to GitHub)
#   infra/aws/app/deploy.sh rollback <tag>   app.earthgrep.com <- an earlier release tag
#   infra/aws/app/deploy.sh status      what each stack runs on each VM
#   infra/aws/app/deploy.sh refresh     after a secret changed: both stacks re-read their secrets and restart, same commit
#   infra/aws/app/deploy.sh keycheck    each stack's agents: Anthropic key suffix (last 4 chars) and the API's answer
# Kubernetes (k3s over both App VMs; infra/k8s/README.md). Run `deploy.sh dev` once first: it installs the VM scripts.
#   infra/aws/app/deploy.sh k8s-install       install k3s: server on eg-app-1, agent on the others (idempotent)
#   infra/aws/app/deploy.sh to-k8s dev|app    that stack -> Kubernetes, same commit, no downtime: first on a spare
#                                             port (dev 9011, app 9010), then its own port (dev 9001, app 9000), then
#                                             its compose containers stop
#   infra/aws/app/deploy.sh to-compose dev|app   back to compose; that stack's Kubernetes namespace is deleted
#   infra/aws/app/deploy.sh k8s-status        nodes, pods (which VM), HPA, CPU/memory
#   infra/aws/app/deploy.sh k8s-scale api <n>            scale the API by hand (the next deploy resets it to 2)
#   infra/aws/app/deploy.sh k8s-scale agents <n|auto>    pin the workers to n copies, or back to the autoscaler (2-4)
# With a stack on Kubernetes, `deploy.sh dev [ref]`, `release`, `rollback` and `refresh` deploy there (deploy-stack.sh
# reads the stack's RUNTIME).
# Needs `aws login --profile earthgrep-mgmt` (or AWS_PROFILE). Never prints secrets.
set -euo pipefail
export AWS_PROFILE=${AWS_PROFILE:-earthgrep-mgmt} AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
# Only the Earthgrep Management Account; never Linus's personal account (cs2680-cli, 5085...).
[ "$ACCOUNT" = 094028239533 ] || { echo "refusing: profile $AWS_PROFILE is account $ACCOUNT" >&2; exit 1; }
cd "$(dirname "$0")/../../.."

ids=$(aws ec2 describe-instances --filters Name=tag:Role,Values=earthgrep-app-vm Name=instance-state-name,Values=running \
  --query 'Reservations[].Instances[].InstanceId' --output text)
[ -n "$ids" ] || { echo "no running App VM (tag Role=earthgrep-app-vm)" >&2; exit 1; }

wait_cmd() {   # wait_cmd <command id> <instance id>: until SSM has a final status, at most 30 min. Not `aws ssm wait
  # command-executed`: that waiter gives up after ~100 s while a deploy is still building.
  local st i
  for i in $(seq 360); do
    st=$(aws ssm get-command-invocation --command-id "$1" --instance-id "$2" --query Status --output text 2>/dev/null) \
      || st=Pending   # right after send-command the invocation may not exist yet
    case $st in Pending | InProgress | Delayed) sleep 5 ;; Success) return 0 ;; *) return 1 ;; esac
  done
  return 1
}

run() {   # run <comment> <shell command>: on every App VM (or $targets), wait, print each VM's output; fail if any failed
  local cmd_id status=0 id on=${targets:-$ids}
  cmd_id=$(aws ssm send-command --document-name AWS-RunShellScript --instance-ids $on --comment "$1" \
    --timeout-seconds 1800 --parameters "$(python3 -c 'import json,sys; print(json.dumps({"commands": [sys.argv[1]], "executionTimeout": ["1800"]}))' "$2")" \
    --query Command.CommandId --output text)
  for id in $on; do
    wait_cmd "$cmd_id" "$id" || status=1
    echo "== $id"
    aws ssm get-command-invocation --command-id "$cmd_id" --instance-id "$id" \
      --query '[Status, StandardOutputContent, StandardErrorContent]' --output text | tail -n "${tail_lines:-25}"
  done
  return $status
}

VM=/opt/earthgrep/bin/deploy-stack.sh
BIN=/opt/earthgrep/bin
K3S_SERVER_IP=10.40.1.21   # eg-app-1: the k3s server (infra/aws/app/vm/k3s-install.sh)
server=$(aws ec2 describe-instances --filters Name=tag:Role,Values=earthgrep-app-vm Name=instance-state-name,Values=running \
  "Name=private-ip-address,Values=$K3S_SERVER_IP" --query 'Reservations[].Instances[].InstanceId' --output text)
KUBECTL="k3s kubectl"
need_k8s_scripts="[ -x $BIN/k8s-apply.sh ] || { echo 'VM scripts too old: run  deploy.sh dev  first'; exit 1; }"
# keycheck, on a VM: each stack's agents container calls the Anthropic API (model list: free) with the keys it has and
# prints only the last 4 characters of each key. The Python goes in on stdin, so no key is ever in argv or the output.
read -r -d '' KEYCHECK <<'SH' || true
for s in dev app; do
  c=$(docker ps -q --filter label=com.docker.compose.project=eg-$s --filter label=com.docker.compose.service=agents | head -n 1)
  echo "eg-$s agents:"
  if [ -n "$c" ]; then exe=(docker exec -i "$c")
  elif [ -s /etc/rancher/k3s/k3s.yaml ] && k3s kubectl get ns "eg-$s" >/dev/null 2>&1; then   # stack on Kubernetes
    echo "  (Kubernetes, one worker pod)"; exe=(k3s kubectl -n "eg-$s" exec -i deploy/agents --)
  else echo "  not running here"; continue; fi
  "${exe[@]}" python - <<'PY'
import os
import urllib.error
import urllib.request

for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY_FALLBACK"):
    key = os.environ.get(name, "")
    if not key:
        print(f"  {name}: not set")
        continue
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/models?limit=1",
        headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
    )
    try:
        code = urllib.request.urlopen(req, timeout=15).status
    except urllib.error.HTTPError as err:
        code = err.code
    except Exception as err:  # noqa: BLE001 - report any network error by its type, never the key
        code = type(err).__name__
    print(f"  {name}: ...{key[-4:]} -> {code} {'OK' if code == 200 else 'FAILED'}")
PY
done
SH
# The VM scripts themselves come from the commit being deployed to dev (a separate checkout, /opt/earthgrep/tools).
tools() { echo "git -C /opt/earthgrep/tools fetch -q --tags --force origin && git -C /opt/earthgrep/tools checkout -q --detach $1 && install -m 755 /opt/earthgrep/tools/infra/aws/app/vm/*.sh /opt/earthgrep/bin/"; }
case ${1:-} in
  dev)
    git fetch -q origin main --tags
    sha=$(git rev-parse --verify "${2:-origin/main}^{commit}")
    echo "dev <- $(git log -1 --format='%h %s' "$sha")"
    run "dev $sha" "$(tools "$sha") && $VM dev $sha"
    ;;
  release)
    devs=$(run "dev commit" "cat /opt/earthgrep/dev/DEPLOYED" | grep -Eo '[0-9a-f]{40}' | sort -u)
    [ "$(grep -c . <<<"$devs")" = 1 ] || { echo "dev differs between VMs or is empty: $devs" >&2; exit 1; }
    git fetch -q origin --tags --force
    # Release tag vYYYY.MM.DD[.n] (Boston date), reused if this commit already has one.
    tag=$(git tag --points-at "$devs" --list 'v20*' | sort -V | tail -n 1)
    if [ -z "$tag" ]; then
      tag=v$(TZ=America/New_York date +%Y.%m.%d) n=1
      while git rev-parse -q --verify "refs/tags/$tag" >/dev/null; do n=$((n + 1)); tag=v$(TZ=America/New_York date +%Y.%m.%d).$n; done
      git tag -a "$tag" -m "release $tag" "$devs"
      git push -q origin "refs/tags/$tag"
    fi
    echo "app <- $tag = $(git log -1 --format='%h %s' "$devs")"
    run "release $tag" "$VM app $tag"
    ;;
  rollback)
    tag=${2:?usage: deploy.sh rollback vYYYY.MM.DD[.n]}
    run "rollback $tag" "$VM app $tag"
    ;;
  status)
    run status 'for s in app dev; do printf "%s %s %s\n" $s "$(cat /opt/earthgrep/$s/DEPLOYED 2>/dev/null || echo placeholder)" \
      "$(curl -fsS --max-time 3 http://127.0.0.1:$([ $s = app ] && echo 9000 || echo 9001)/health || echo DOWN)"; done'
    # the search box as the apps see it: cold regions, S3 mirror, one cold and one hot test search (read only)
    echo "== search box"
    bash infra/aws/app/search-health.sh || echo "search health failed"
    ;;
  refresh)
    # deploy-stack.sh --boot rewrites the stack's .env from Secrets Manager and runs `up` on the commit it already
    # runs; compose recreates the containers whose environment changed. Both stacks, even if the first fails.
    run "refresh secrets" "$VM dev --boot; d=\$?; $VM app --boot; a=\$?; [ \$d = 0 ] && [ \$a = 0 ]"
    ;;
  keycheck)
    run keycheck "$KEYCHECK"
    ;;
  k8s-install)
    [ -n "$server" ] || { echo "k3s server VM ($K3S_SERVER_IP) is not running" >&2; exit 1; }
    targets=$server run "k3s server" "$need_k8s_scripts && $BIN/k3s-install.sh"
    agents=$(tr '\t ' '\n\n' <<<"$ids" | grep -vx "$server" | tr '\n' ' ' || true)
    [ -z "${agents// /}" ] || targets=$agents run "k3s agents" "$need_k8s_scripts && $BIN/k3s-install.sh"
    targets=$server run "k3s nodes" "$KUBECTL wait --for=condition=Ready node --all --timeout=180s && $KUBECTL get nodes -o wide"
    ;;
  to-k8s)
    st=${2:-}
    [[ $st =~ ^(dev|app)$ ]] || { echo "usage: deploy.sh to-k8s dev|app" >&2; exit 2; }
    [ "$st" = app ] && port=9000 spare=9010 || port=9001 spare=9011
    # app: only a released stack moves (the placeholder page has no Kubernetes form)
    [ "$st" = dev ] || run "app release" '[ -s /opt/earthgrep/app/RELEASE ] && cat /opt/earthgrep/app/RELEASE' >/dev/null \
      || { echo "app has no release yet: run  deploy.sh release  first" >&2; exit 1; }
    # 1. Kubernetes <stack> on a spare port beside compose, same commit. Nothing changes for users; its workers already
    #    take jobs from the stack's queue next to the compose ones.
    run "k8s $st preview" "$need_k8s_scripts && EG_RUNTIME=k8s EG_K8S_PORT=$spare $VM $st --boot"
    # 2. Service onto the stack's own port. kube-proxy's NodePort rule catches loopback traffic before Docker's port
    #    forward does, so <stack>.earthgrep.com moves to Kubernetes without a gap; compose is still running.
    targets=$server run "k8s $st on $port" "$BIN/k8s-apply.sh $st \$(cat /opt/earthgrep/$st/DEPLOYED) $port"
    run "check $port" "curl -fsS --max-time 5 http://127.0.0.1:$port/health"
    # 3. Mark the stack as k8s on every VM (deploy, refresh and boot follow it) and stop its compose containers (the
    #    workers drain).
    run "compose $st off" "echo k8s >/opt/earthgrep/$st/RUNTIME && cd /opt/earthgrep/$st/repo && docker compose --profile app rm -sf api agents"
    targets=$server tail_lines=40 run "k8s status" "$KUBECTL -n eg-$st get deploy,hpa,pods -o wide"
    ;;
  to-compose)
    st=${2:-}
    [[ $st =~ ^(dev|app)$ ]] || { echo "usage: deploy.sh to-compose dev|app" >&2; exit 2; }
    [ "$st" = app ] && port=9000 || port=9001
    # Compose first (same commit), then delete the stack's namespace: its Service no longer catches the port.
    run "compose $st on" "rm -f /opt/earthgrep/$st/RUNTIME && $VM $st --boot"
    targets=$server run "k8s $st off" "$KUBECTL delete namespace eg-$st --ignore-not-found --wait=true --timeout=10m"
    run "check $port" "curl -fsS --max-time 5 http://127.0.0.1:$port/health"
    ;;
  k8s-status)
    targets=$server tail_lines=60 run "k8s status" "$KUBECTL get nodes -o wide && echo && \
      $KUBECTL get deploy,hpa,pods -A -l app.kubernetes.io/part-of=earthgrep -o wide && echo && \
      ($KUBECTL top nodes && $KUBECTL top pods -A -l app.kubernetes.io/part-of=earthgrep || echo 'metrics not ready yet')"
    ;;
  k8s-scale)
    what=${2:-} n=${3:-} stack=${4:-dev}
    [[ $what =~ ^(api|agents)$ && $n =~ ^([0-9]+|auto)$ && $stack =~ ^(dev|app)$ && ! ($what = api && $n = auto) ]] \
      || { echo "usage: deploy.sh k8s-scale api <n> [dev|app]   or   deploy.sh k8s-scale agents <n|auto> [dev|app]" >&2; exit 2; }
    if [ "$what" = api ]; then
      cmd="$KUBECTL -n eg-$stack scale deploy/api --replicas=$n"
    else   # the HPA owns the agents' count: <n> pins it (min = max = n, applies at once), auto = back to 2..4 on CPU
      [ "$n" = auto ] && lo=2 hi=4 || lo=$n hi=$n
      cmd="$KUBECTL -n eg-$stack patch hpa agents --type=merge -p '{\"spec\": {\"minReplicas\": $lo, \"maxReplicas\": $hi}}'"
      [ "$n" = auto ] && n=""   # nothing fixed to wait for
    fi
    # Scale, wait until the Deployment has that many ready copies (a removed worker drains for up to 5.5 min), show
    # where the copies run. The output (with times) is the scaling log for the MS5 report.
    wait_n=""
    [ -z "$n" ] || wait_n="for i in \$(seq 120); do r=\$($KUBECTL -n eg-$stack get deploy/$what -o jsonpath='{.status.readyReplicas}/{.status.replicas}/{.spec.replicas}'); \
        [ \"\$r\" = \"$n/$n/$n\" ] && break; sleep 5; done; echo \"ready/current/wanted: \$r\" && "
    targets=$server tail_lines=40 run "k8s scale $what ${n:-auto}" "TZ=America/New_York date && $cmd && sleep 2 && $wait_n\
      TZ=America/New_York date && $KUBECTL -n eg-$stack get hpa && $KUBECTL -n eg-$stack get pods -l app.kubernetes.io/name=$what -o wide"
    ;;
  *) sed -n '2,22p' "$0"; exit 2 ;;
esac
