#!/usr/bin/env bash
# Runs ON the k3s server VM (eg-app-1), as root. Applies one stack's app tier to the cluster (infra/k8s/README.md):
#   k8s-apply.sh <app|dev> <sha> [port]   images earthgrep-{api,agents}:<sha7>, settings from /opt/earthgrep/<stack>/.env
#                                         (written by deploy-stack.sh), Service on 127.0.0.1:<port> (default: the
#                                         stack's port, 9001 for dev); waits for the rollout and /health
# Called by deploy-stack.sh when the stack's runtime is k8s. It waits until EVERY node has both images (deploy-stack.sh
# builds and imports them on each VM at the same time), so no pod lands on a node without its image.
set -euo pipefail
STACK=${1:?usage: k8s-apply.sh app|dev <sha> [port]}
SHA=${2:?usage: k8s-apply.sh app|dev <sha> [port]}
EG=${EG_ROOT:-/opt/earthgrep}
DIR=$EG/$STACK
REPO=${EG_K8S_REPO:-$DIR/repo}
log() { echo "$(date -u +%FT%TZ) [k8s-apply $STACK] $*"; }
case $STACK in
  app) PORT=${3:-9000} REDIS_DB=0 ;;
  dev) PORT=${3:-9001} REDIS_DB=1 ;;
  *) echo "stack must be app or dev" >&2; exit 2 ;;
esac
NS=eg-$STACK TAG=${SHA:0:7}
kubectl() { ${EG_KUBECTL:-k3s kubectl} "$@"; }

# --- 1. wait until every node lists both images (kubelet reports them in the node status) --------------------------
want="docker.io/library/earthgrep-api:$TAG docker.io/library/earthgrep-agents:$TAG"
for i in $(seq 180); do
  missing=$(kubectl get nodes -o json | python3 -c '
import json, sys
want = sys.argv[1].split()
for n in json.load(sys.stdin)["items"]:
    st = n.get("status") or {}  # a node that has not reported yet can carry null conditions/images
    ready = any(c.get("type") == "Ready" and c.get("status") == "True" for c in st.get("conditions") or [])
    names = {x for im in st.get("images") or [] for x in im.get("names") or []}
    lack = [w for w in want if w not in names]
    if ready and lack:
        print(n["metadata"]["name"], *lack, end="; ")
' "$want")
  [ -n "$missing" ] || break
  [ $((i % 6)) = 1 ] && log "waiting for images on: $missing"
  sleep 5
done
[ -z "$missing" ] || { log "ERROR: images still missing after 15 min: $missing"; exit 1; }

# --- 2. render: the stack's overlay + image tag + port + settings as a generated Secret ------------------------------
# The Secret's name carries a hash of its content (eg-env-<hash>), so changed settings or a rotated secret roll the pods.
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
chmod 700 "$WORK"
set -a
# shellcheck source=/dev/null
source "$DIR/.env"   # single-quoted KEY='value' lines written by deploy-stack.sh (q()); never printed
set +a
{
  # Everything the containers read, without compose's own keys; values unquoted (kubectl reads them verbatim).
  sed -nE "/^(COMPOSE_[A-Z_]*|EARTHGREP_HOST_DATA)=/d; s/^([A-Z][A-Z0-9_]*)='(.*)'$/\1=\2/p" "$DIR/.env"
  # What infra/compose/aws-app.yml (x-aws-env) computes for compose (EARTHGREP_LAYER and _STORE are in .env already)
  echo "DATABASE_URL=postgresql://$EG_DB_USER:$POSTGRES_PASSWORD@$EG_DATA_HOST:5432/$EG_DB_NAME"
  echo "REDIS_URL=redis://:$REDIS_PASSWORD@$EG_DATA_HOST:6379/${EG_REDIS_DB:-$REDIS_DB}"
  echo "EARTHGREP_SEARCH_URL=${EG_K8S_SEARCH_URL:-http://$EG_SEARCH_HOST:9200}"
  echo "PORT=9000"
} >"$WORK/stack.env"
cat >"$WORK/kustomization.yaml" <<YAML
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
namespace: $NS
resources: [overlay]
images:
  - { name: earthgrep-api, newTag: "$TAG" }
  - { name: earthgrep-agents, newTag: "$TAG" }
secretGenerator:
  - { name: eg-env, envs: [stack.env], options: { labels: { earthgrep/env: "1" } } }
patches:
  - target: { kind: Service, name: api }
    patch: '[{"op": "replace", "path": "/spec/ports/0/nodePort", "value": $PORT}]'
YAML
cp -r "$REPO/infra/k8s" "$WORK/k8s"   # kustomize only reads below its own folder
ln -s "k8s/overlays/$STACK" "$WORK/overlay"
kubectl kustomize "$WORK" >"$WORK/all.yaml"

# --- 3. apply, wait, check ------------------------------------------------------------------------------------------
log "apply $TAG to namespace $NS (Service on 127.0.0.1:$PORT)"
kubectl apply -f "$WORK/all.yaml"
kubectl -n "$NS" rollout status deploy/api --timeout=15m
kubectl -n "$NS" rollout status deploy/agents --timeout=15m
ENV_SECRET=$(kubectl -n "$NS" get deploy api -o jsonpath='{.spec.template.spec.containers[0].envFrom[0].secretRef.name}')
# Older settings Secrets (from earlier deploys) once nothing uses them any more
for old in $(kubectl -n "$NS" get secret -l earthgrep/env=1 -o name); do
  [ "$old" = "secret/$ENV_SECRET" ] || kubectl -n "$NS" delete "$old"
done
for _ in $(seq 24); do curl -fsS --max-time 3 "http://127.0.0.1:$PORT/health" >/dev/null && break; sleep 5; done
curl -fsS --max-time 3 "http://127.0.0.1:$PORT/health" >/dev/null || { log "ERROR: no /health on 127.0.0.1:$PORT"; exit 1; }
log "up: $TAG on 127.0.0.1:$PORT"
kubectl -n "$NS" get deploy,hpa,pods -o wide
