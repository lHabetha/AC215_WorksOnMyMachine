#!/usr/bin/env bash
# Run a long job detached in tmux session NAME. Output goes to $BG_DIR/NAME.log (with start and end lines). When
# the command ends, the run directories it wrote are backed up to the bucket (scripts/run_and_backup.sh; settings
# BENCH_*), and only then the exit code goes to $BG_DIR/NAME.exit, whether it succeeded or failed. A watcher can then tell
# "finished" (.exit = 0), "failed" (.exit != 0, also a child killed by a signal, e.g. OOM: 137) and "died"
# (session gone, no .exit: the tmux session or the VM went away) apart; a done-marker alone cannot.
# BG_DIR defaults to ~/bg on the boot disk, which survives a VM stop (the SSDs do not).
#   scripts/bg.sh NAME -- env EARTHGREP_DATA_DIR=/mnt/data uv run python -m ...
# Pass environment variables through `env` inside the command: a running tmux server keeps its own environment.
set -euo pipefail

BG_DIR=${BG_DIR:-$HOME/bg}
[[ $# -ge 3 && $2 == -- ]] || { echo "usage: $0 NAME -- COMMAND [ARGS...]" >&2; exit 2; }
name=$1
shift 2
[[ $name =~ ^[A-Za-z0-9_-]+$ ]] || { echo "NAME may only hold letters, digits, _ and -" >&2; exit 2; }
mkdir -p "$BG_DIR"
for f in "$BG_DIR/$name".{log,exit}; do
  [[ -e $f ]] && { echo "$f exists: pick a new NAME (old runs are evidence, never overwritten)" >&2; exit 1; }
done
tmux has-session -t "=$name" 2>/dev/null && { echo "tmux session $name already exists" >&2; exit 1; }

log=$BG_DIR/$name.log
run_and_backup=$(cd "$(dirname "$0")" && pwd)/run_and_backup.sh
cat >"$BG_DIR/$name.sh" <<EOF
[[ -f \$HOME/.local/bin/env ]] && source \$HOME/.local/bin/env
echo "bg: start \$(date -u +%FT%TZ) on \$(hostname), command in $(printf %q "$BG_DIR/$name.sh")" >$(printf %q "$log")
cd $(printf %q "$PWD") >>$(printf %q "$log") 2>&1 && $(printf %q "$run_and_backup") -- $(printf '%q ' "$@") >>$(printf %q "$log") 2>&1
rc=\$?
echo "bg: end \$(date -u +%FT%TZ) exit \$rc" >>$(printf %q "$log")
echo \$rc >$(printf %q "$BG_DIR/$name.exit.tmp") && mv $(printf %q "$BG_DIR/$name.exit.tmp") $(printf %q "$BG_DIR/$name.exit")
EOF
tmux new-session -d -s "$name" bash "$BG_DIR/$name.sh"
echo "started $name: log $log, exit code -> $BG_DIR/$name.exit"
