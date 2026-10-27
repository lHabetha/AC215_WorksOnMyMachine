#!/usr/bin/env bash
# Once (and to rotate): a new read-only GitHub deploy key for the App VMs. The private key goes base64-encoded into
# Secrets Manager earthgrep/shared/GITHUB_DEPLOY_KEY_B64 (the slot is created by infra/aws/app.py); the public key is
# added to the repo as a read-only deploy key "earthgrep-aws-app-vms" (gh, needs repo admin). The private key only
# ever exists in a temp dir that is deleted at exit, and is never printed.
set -euo pipefail
export AWS_PROFILE=${AWS_PROFILE:-earthgrep-mgmt} AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
# IPv6 to AWS is black-holed on Linus's Mac network: without a short connect timeout the CLI waits minutes per call.
aws() { command aws --cli-connect-timeout 2 "$@"; }
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
[ "$ACCOUNT" = 094028239533 ] || { echo "refusing: profile $AWS_PROFILE is account $ACCOUNT" >&2; exit 1; }
REPO=lHabetha/AC215_WorksOnMyMachine
TITLE=earthgrep-aws-app-vms

tmp=$(mktemp -d) && trap 'rm -rf "$tmp"' EXIT
ssh-keygen -q -t ed25519 -N '' -C "$TITLE (read-only)" -f "$tmp/key"
base64 <"$tmp/key" | tr -d '\n' >"$tmp/key.b64"
aws secretsmanager put-secret-value --secret-id earthgrep/shared/GITHUB_DEPLOY_KEY_B64 \
  --secret-string "file://$tmp/key.b64" --query VersionId --output text >/dev/null
for id in $(gh api "repos/$REPO/keys" --jq ".[] | select(.title == \"$TITLE\") | .id"); do
  gh api -X DELETE "repos/$REPO/keys/$id" >/dev/null   # the old key of a rotation
done
gh api -X POST "repos/$REPO/keys" -f title="$TITLE" -f key="$(cat "$tmp/key.pub")" -F read_only=true --jq .id >/dev/null
echo "deploy key $TITLE stored in earthgrep/shared/GITHUB_DEPLOY_KEY_B64 and added to $REPO (read-only)"
