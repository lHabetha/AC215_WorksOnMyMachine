#!/usr/bin/env bash
# Runs ON an agent lab VM, as root: `sudo eg-set-key` in a shell there (infra/aws/lab/README.md §3). Stores the lab
# owner's own Anthropic API key in /opt/earthgrep/lab/anthropic.key (0600, root) and redeploys what runs, so the agent
# uses it. The key never goes through AWS, Pulumi, git or SSM Run Command (which keeps command history). Input hidden.
#   sudo eg-set-key            paste the key, Enter
#   sudo eg-set-key --remove   delete it (the agent then cannot answer)
set -euo pipefail
EG=${EG_ROOT:-/opt/earthgrep}
KEY=$EG/lab/anthropic.key
mkdir -p "$EG/lab"
if [ "${1:-}" = --remove ]; then
  rm -f "$KEY" && echo "removed $KEY"
else
  IFS= read -r -s -p "Anthropic API key (input hidden, Enter when done): " value; echo
  value="${value//[[:space:]]/}"
  [[ $value == sk-ant-* ]] || { echo "that does not look like an Anthropic key (sk-ant-...); nothing changed" >&2; exit 2; }
  (umask 077; printf '%s' "$value" >"$KEY.tmp") && mv "$KEY.tmp" "$KEY"
  unset value
  echo "stored in $KEY (root only)"
fi
exec "$EG/bin/deploy-lab.sh" --boot   # same commit as before, new .env
