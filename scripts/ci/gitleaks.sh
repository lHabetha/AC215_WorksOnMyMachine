#!/usr/bin/env bash
# Secret scan for CI. On a pull request only the PR's own commits are scanned (BASE_SHA..HEAD_SHA): everything older
# is already on main and was scanned when it got there. Without BASE_SHA (nightly, milestone push, manual run) the
# whole history is scanned. Needs a checkout with fetch-depth: 0.
set -euo pipefail
range=()
if [ -n "${BASE_SHA:-}" ] && [ -n "${HEAD_SHA:-}" ]; then range=(--log-opts="$BASE_SHA..$HEAD_SHA"); fi
docker run --rm -v "$PWD:/repo" ghcr.io/gitleaks/gitleaks:v8.30.0 git --redact -v "${range[@]}" /repo
