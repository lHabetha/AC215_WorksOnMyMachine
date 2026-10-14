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
paths=(pyproject.toml uv.lock .python-version src experiments/bench-40m)
[[ -n $(git status --porcelain -- "${paths[@]}") ]] && commit="$commit-dirty"

# -z / --null: file names travel unquoted. A tracked file deleted but not staged makes tar fail (pipefail): sync stops.
git ls-files -z -co --exclude-standard -- "${paths[@]}" |
  COPYFILE_DISABLE=1 tar --no-xattrs --no-fflags --null -czf - -T - |
  CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud compute ssh "$VM" --zone="$ZONE" --quiet \
    --command="rm -f ~/repo/GIT_COMMIT && mkdir -p ~/repo/experiments/bench-40m && rm -rf ~/repo/src &&
      find ~/repo/experiments/bench-40m -mindepth 1 -maxdepth 1 ! -name .venv -exec rm -rf {} + &&
      tar xzf - -C ~/repo && echo $commit > ~/repo/GIT_COMMIT && echo synced $commit"
