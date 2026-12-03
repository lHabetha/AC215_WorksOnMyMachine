#!/usr/bin/env bash
# The search box's state as the apps see it (from a laptop or the ops runner: `search-health` in infra/aws/ops/go/):
#   infra/aws/app/search-health.sh            the search box the apps use (EG_SEARCH_HOST in the VM's vm.env)
#   infra/aws/app/search-health.sh 10.40.1.N  another search box, e.g. a new one before the apps switch to it
# Runs on ONE App VM through SSM (the data box may only send commands to App VMs): GET /health of the search service
# (layers, cold_regions per layer, S3 mirror), then two small searches with a random vector, one in a cold region
# (CA-QB, Quebec) and one in a hot one (US-RI), and prints their stats: the cold one should show s3_requests > 0
# (hot/cold tiers, docs/hot-cold-tiers.md). Read only (a search only fills the S3 cache). Needs
# `aws login --profile earthgrep-mgmt`. Prints no secret.
set -euo pipefail
export AWS_PROFILE=${AWS_PROFILE:-earthgrep-mgmt} AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
aws() { command aws --cli-connect-timeout 2 "$@"; }   # IPv6 to AWS is black-holed on Linus's Mac network
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
[ "$ACCOUNT" = 094028239533 ] || { echo "refusing: profile $AWS_PROFILE is account $ACCOUNT" >&2; exit 1; }

id=$(aws ec2 describe-instances --filters Name=tag:Role,Values=earthgrep-app-vm Name=instance-state-name,Values=running \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)
[ -n "$id" ] && [ "$id" != None ] || { echo "no running App VM (tag Role=earthgrep-app-vm)" >&2; exit 1; }

host=${1:-}
[ -z "$host" ] || [[ "$host" =~ ^10\.40\.1\.[0-9]{1,3}$ ]] || { echo "host must be 10.40.1.N" >&2; exit 1; }

# POSIX sh: SSM's AWS-RunShellScript may run this with dash. The token stays on the VM (an env var of python3).
read -r -d '' REMOTE <<'VM' || true
set -eu
. /opt/earthgrep/vm.env
[ -z "${EG_HOST_OVERRIDE:-}" ] || EG_SEARCH_HOST=$EG_HOST_OVERRIDE
T=$(aws secretsmanager get-secret-value --region "$AWS_REGION" --secret-id earthgrep/shared/SEARCH_INTERNAL_TOKEN --query SecretString --output text)
export T EG_SEARCH_HOST
python3 - <<'PY'
import json, os, random, time, urllib.request
base = f"http://{os.environ['EG_SEARCH_HOST']}:9200"
def call(path, body=None):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body else None,
                                 headers={"X-Internal-Token": os.environ["T"], "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read())
h = call("/health")
print("health:", json.dumps({k: h.get(k) for k in ("status", "build_id", "cold_regions", "remote_layers")}))
print("mirror:", json.dumps({k: (h.get("mirror") or {}).get(k) for k in ("used_gb", "max_gb", "free_gb")}))
hist = h.get("history") or {}
print("cold:", json.dumps(h.get("cold")))   # from_s3, and the errors that kept the cold regions on disk (#315)
print("history:", json.dumps({k: hist.get(k) for k in ("build_id", "regions", "cold_regions") if k in hist}))
mem = h.get("memory") or {}  # RAM and load (earthgrep_search.memload): would a 64 GB box do?
print("memory host:", json.dumps(mem.get("host")))
print("memory container:", json.dumps(mem.get("container")), "fit_64gb:", json.dumps(mem.get("fit_64gb")))
print("load:", json.dumps(mem.get("load")))
for region in ("CA-QB", "US-RI"):
    v = [random.gauss(0, 1) for _ in range(64)]
    t = time.time()
    # the v2 body (scan_rule): its stats name the cold regions (hot/cold code, #298); an older search build lacks the key
    r = call("/v1/search", {"vector": v, "regions": [region], "k_sites": 5, "scan_rule": "base", "return_cells": True})
    st = r.get("stats", {})
    keep = ("regions", "cells_scanned", "s3_requests", "s3_bytes", "cold_regions")
    out = {k: st[k] for k in keep if k in st} | {"has_cold_key": "cold_regions" in st}
    print(f"search {region}: {round(time.time() - t, 1)} s", json.dumps(out))
PY
VM
REMOTE="EG_HOST_OVERRIDE='$host'"$'\n'"$REMOTE"

cmd=$(aws ssm send-command --document-name AWS-RunShellScript --instance-ids "$id" --comment "search health" \
  --parameters "$(python3 -c 'import json,sys; print(json.dumps({"commands": [sys.argv[1]]}))' "$REMOTE")" \
  --query Command.CommandId --output text)
status=0
aws ssm wait command-executed --command-id "$cmd" --instance-id "$id" 2>/dev/null || status=1
aws ssm get-command-invocation --command-id "$cmd" --instance-id "$id" \
  --query '[Status, StandardOutputContent, StandardErrorContent]' --output text
exit $status
