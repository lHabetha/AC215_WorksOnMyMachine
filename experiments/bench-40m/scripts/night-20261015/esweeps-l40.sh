#!/usr/bin/env bash
# Phase E timing runs on an otherwise idle machine, one after another; each step logs its exit code and the chain
# goes on, so one failure does not block the others. Exit code = number of failed steps.
set -uo pipefail
cd ~/repo/experiments/bench-40m
export EARTHGREP_DATA_DIR=/mnt/data
EX=20261015T010021Z-55ca56cd SIM=20261015T060918Z-25fcf599
until [[ -f ~/bg/assign-l40-k16384.exit ]]; do sleep 30; done
echo "assignment job ended with $(cat ~/bg/assign-l40-k16384.exit); load $(cat /proc/loadavg)"
fails=0
step() { echo "== $(date -u +%T) $*"; "$@"; rc=$?; echo "== rc=$rc"; [[ $rc -eq 0 ]] || fails=$((fails + 1)); }
step uv run python -m bench40m.baseline --exact-run $EX --level 40 --threads 32 --data-dir /mnt/data
for v in pca32-b4 sign64 pca24-b4; do
  step uv run python -m bench40m.sweep --variant $v --exact-run $EX --sim-run $SIM --level 40 --shards 64 --threads 64 --data-dir /mnt/data
done
step ~/repo/experiments/bench-40m/scripts/backup.sh --levels "" --runs-prefix runs-c4d-highmem-64-lssd
exit $fails
