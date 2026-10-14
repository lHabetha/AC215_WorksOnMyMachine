#!/usr/bin/env bash
# Copy the code the VM needs (workspace root files, src/, experiments/bench-40m) to ~/repo on the VM over
# `gcloud compute ssh`. Tracked and new-but-not-ignored files only, so .venv/, data/ and out/ never leave the Mac.
# Code directories are replaced (venvs kept), so renamed or deleted files never linger on the VM.
# No git and no GitHub credentials on the VM: the commit is written to ~/repo/GIT_COMMIT for run.json.
set -euo pipefail

VM=earthgrep-bench
ZONE=us-central1-c
while [[ $# -gt 0 ]]; do
  case $1 in
    --vm) VM=$2; shift 2 ;;
    --zone) ZONE=$2; shift 2 ;;
    *) echo "usage: $0 [--vm NAME] [--zone ZONE]" >&2; exit 2 ;;
  esac
done

cd "$(git rev-parse --show-toplevel)"
commit=$(git rev-parse HEAD)
[[ -n $(git status --porcelain -- src experiments/bench-40m pyproject.toml uv.lock) ]] && commit="$commit-dirty"

git ls-files -co --exclude-standard -- pyproject.toml uv.lock .python-version src experiments/bench-40m |
  COPYFILE_DISABLE=1 tar --no-xattrs --no-fflags -czf - -T - |
  CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud compute ssh "$VM" --zone="$ZONE" --quiet \
    --command="mkdir -p ~/repo && rm -rf ~/repo/src ~/repo/experiments/bench-40m/{src,tests,scripts,vm} && tar xzf - -C ~/repo && echo $commit > ~/repo/GIT_COMMIT && echo synced $commit"
