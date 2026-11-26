#!/usr/bin/env bash
# Once, from the Mac, after `aws login --profile earthgrep-mgmt`, from a checkout of the latest main:
#   bash infra/aws/app/k8s-pulumi.sh
# Targeted `pulumi up` for the k3s cluster over the two App VMs (infra/k8s/README.md). It only creates; nothing is
# updated or deleted, and no VM restarts:
#   3 security group rules  eg-app -> eg-app on 6443/tcp (k3s API), 10250/tcp (kubelet), 8472/udp (pod network)
#   1 random password + 1 secret + 1 secret version   earthgrep/shared/K3S_TOKEN (the cluster join token)
# The preview must say "6 to create" and nothing else. Answer "yes" only then.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
git fetch -q origin main
if [ "$(git rev-parse HEAD)" != "$(git rev-parse origin/main)" ]; then
  echo "this checkout is not the latest main: run  git checkout main && git pull  first" >&2
  exit 1
fi
source infra/aws/common.sh
U=urn:pulumi:prod::earthgrep
(
  cd infra/aws
  pulumi login "$PULUMI_BACKEND_URL"
  pulumi stack select prod
  pulumi up \
    --target "$U::aws:vpc/securityGroupIngressRule:SecurityGroupIngressRule::app-6443-from-app" \
    --target "$U::aws:vpc/securityGroupIngressRule:SecurityGroupIngressRule::app-10250-from-app" \
    --target "$U::aws:vpc/securityGroupIngressRule:SecurityGroupIngressRule::app-8472-from-app" \
    --target "$U::random:index/randomPassword:RandomPassword::k3s-token" \
    --target "$U::aws:secretsmanager/secret:Secret::earthgrep-shared-K3S_TOKEN" \
    --target "$U::aws:secretsmanager/secretVersion:SecretVersion::earthgrep-shared-K3S_TOKEN"
)
echo "done: the App VMs can now form one k3s cluster (next: infra/aws/app/deploy.sh k8s-install)"
