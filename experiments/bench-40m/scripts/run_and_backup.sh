#!/usr/bin/env bash
# Run COMMAND, then back up every run directory it wrote (DATA/runs/<run_id> whose run.json changed while it ran)
# before returning, so a finished run is in the bucket even if whatever called this dies right after. On 15 Oct
# 2026 a chain that backed up only at its end lost a finished run to a spot preemption.
# Exit code: the command's; the backup's when the command succeeded. Settings from the environment:
#   BENCH_DATA_DIR (default /mnt/data), BENCH_BUCKET (default gs://earthgrep-dev-layers),
#   BENCH_RUNS_PREFIX (default runs-<GCE machine type>: this machine's own prefix, README 5.3)
#   scripts/run_and_backup.sh -- uv run python -m bench40m.fsweep ...
set -uo pipefail

[[ ${1:-} == -- && $# -ge 2 ]] || { echo "usage: $0 -- COMMAND [ARGS...]" >&2; exit 2; }
shift
DATA=${BENCH_DATA_DIR:-/mnt/data}
BUCKET=${BENCH_BUCKET:-gs://earthgrep-dev-layers}
PREFIX=${BENCH_RUNS_PREFIX:-}
if [[ -z $PREFIX ]]; then
  md=http://metadata.google.internal/computeMetadata/v1/instance/machine-type
  mt=$(curl -sf -H Metadata-Flavor:Google "$md") || { echo "not on GCE: set BENCH_RUNS_PREFIX" >&2; exit 2; }
  PREFIX=runs-${mt##*/}
fi

marker=$(mktemp)
"$@"
rc=$?
runs=()
for d in "$DATA"/runs/*/; do
  [[ ${d}run.json -nt $marker ]] && runs+=("$(basename "$d")")
done
rm -f "$marker"
brc=0
if ((${#runs[@]})); then
  args=()
  for r in "${runs[@]}"; do args+=(--run "$r"); done
  "$(dirname "$0")/backup.sh" --data-dir "$DATA" --bucket "$BUCKET" --levels "" --runs-prefix "$PREFIX" "${args[@]}"
  brc=$?
fi
echo "run_and_backup: command exit $rc; backed up ${#runs[@]} run(s) to $BUCKET/$PREFIX: ${runs[*]:-none};" \
  "backup exit $brc"
((rc != 0)) && exit "$rc"
exit "$brc"
