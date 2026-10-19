#!/usr/bin/env bash
# Rest of the night, in the owner priority order. Timing steps run alone (nothing else is started meanwhile).
# Each step logs its exit code; the chain goes on after a failed step. Exit code = number of failed steps.
set -uo pipefail
cd ~/repo/experiments/bench-40m
export EARTHGREP_DATA_DIR=/mnt/data
EX=20261015T010021Z-55ca56cd SIM=20261015T060918Z-25fcf599 TR=20261015T012348Z-1c12cb23
B=~/repo/experiments/bench-40m/scripts/backup.sh
until [[ -f ~/bg/smoke-l40-3.exit ]]; do sleep 15; done
[[ $(cat ~/bg/smoke-l40-3.exit) == 0 ]] || { echo "smoke failed: not starting"; exit 99; }
fails=0
step() { echo "== $(date -u +%T) $*"; "$@"; rc=$?; echo "== rc=$rc"; [[ $rc -eq 0 ]] || fails=$((fails + 1)); }
fsweep() { step uv run python -m bench40m.fsweep --train-run $TR --exact-run $EX --sim-run $SIM --level 40 --threads 64 --data-dir /mnt/data "$@"; }
# priority 3: Phase F, k = 16384 (timing)
for v in pca32-b4 pca48-b4; do
  fsweep --k 16384 --variant $v --m 1 --bounded
  fsweep --k 16384 --variant $v --m 2
done
step $B --levels "" --runs-prefix runs-c4d-highmem-64-lssd
# priority 4: assignments k = 65536 and 4096 in one pass (batch), with CPU sampling
step uv run python -m bench40m.sysmon --out /mnt/data/runs-sysmon-assign-65536-4096.json --every 10 -- env EARTHGREP_DATA_DIR=/mnt/data OPENBLAS_NUM_THREADS=64 OMP_NUM_THREADS=64 uv run python -m bench40m.clusters assign --train-run $TR --k 65536 4096 --ef-search 16 --threads 64 --level 40 --data-dir /mnt/data
for k in 65536 4096; do step $B --levels "" --work clusters-l40-k$k --runs-prefix runs-c4d-highmem-64-lssd; done
# priority 5 (quick, batch): land-type map of k = 4096
step uv run python -m bench40m.landtypes --train-run $TR --k 4096 --level 40 --data-dir /mnt/data
# priority 4: Phase F, k = 65536 (timing)
fsweep --k 65536 --variant pca32-b4 --m 1 --bounded
fsweep --k 65536 --variant pca48-b4 --m 1
step $B --levels "" --runs-prefix runs-c4d-highmem-64-lssd
exit $fails
