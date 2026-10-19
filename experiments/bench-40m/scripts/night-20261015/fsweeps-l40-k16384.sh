#!/usr/bin/env bash
# Phase F timing runs for k = 16384 on an otherwise idle machine, after the Phase E chain. Variant a = m 1 (with the
# radius-bound variant c, --bounded), variant b = m 2. Each step logs its exit code; exit code = failed steps.
set -uo pipefail
cd ~/repo/experiments/bench-40m
export EARTHGREP_DATA_DIR=/mnt/data
EX=20261015T010021Z-55ca56cd SIM=20261015T060918Z-25fcf599 TR=20261015T012348Z-1c12cb23
until [[ -f ~/bg/esweeps-l40-b.exit ]]; do sleep 30; done
echo "Phase E chain ended with $(cat ~/bg/esweeps-l40-b.exit); load $(cat /proc/loadavg)"
fails=0
step() { echo "== $(date -u +%T) $*"; "$@"; rc=$?; echo "== rc=$rc"; [[ $rc -eq 0 ]] || fails=$((fails + 1)); }
for v in pca32-b4 pca48-b4; do
  step uv run python -m bench40m.fsweep --k 16384 --train-run $TR --variant $v --m 1 --bounded --exact-run $EX --sim-run $SIM --level 40 --threads 64 --data-dir /mnt/data
  step uv run python -m bench40m.fsweep --k 16384 --train-run $TR --variant $v --m 2 --exact-run $EX --sim-run $SIM --level 40 --threads 64 --data-dir /mnt/data
done
step ~/repo/experiments/bench-40m/scripts/backup.sh --levels "" --runs-prefix runs-c4d-highmem-64-lssd
exit $fails
