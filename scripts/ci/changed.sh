#!/usr/bin/env bash
# Prints the files this CI run is about, one per line, for the path checks in .github/workflows/*.yml.
#   pull request: the PR's diff against its base (BASE_SHA...HEAD_SHA)
#   nightly:      every file main changed in the last SINCE (default 26 hours; the cron is daily, 2 h of overlap)
#   anything else (manual run, milestone push): prints ALL, meaning "run everything"
# Needs a checkout with fetch-depth: 0.
set -euo pipefail
case "${EVENT:-}" in
  pull_request) git diff --name-only "$BASE_SHA...$HEAD_SHA" ;;
  schedule) git log --since="${SINCE:-26 hours ago}" --name-only --format= | sort -u ;;
  *) echo ALL ;;
esac
