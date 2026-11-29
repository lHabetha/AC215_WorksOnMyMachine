#!/usr/bin/env bash
# release.sh <release> <check sets, comma separated>: validate the agents' checks -> calibrate on DEV -> assemble and build on
# your server -> score on DEV. With PUBLISH=1 it also copies the release to massgis/assessor/<release>/ (a new folder; it
# never replaces one). Never use the set p8: it is a measurement on DEV, not data.
source "$(dirname "$0")/env.sh"
R=$1 SETS=${2//,/ }
[[ "$R" =~ ^ma-[0-9]{8}[a-z0-9]{1,8}$ ]] || { echo "release name like ma-20261201nic1"; exit 1; }
case " $SETS " in *" p8 "*) echo "refused: p8 is a measurement"; exit 1 ;; esac
LAB="$CODE/eval/labels/final.jsonl"; U="$WORK/up/$R-$STAMP"; mkdir -p "$MA_HOME/ver" "$MA_HOME/results"
exists() { aws s3api list-objects-v2 --bucket "$BUCKET" --prefix "$1" --query 'length(Contents || `[]`)' --output text; }
[ "$(exists "massgis/assessor/$R/")" = 0 ] || { echo "refused: $R is already published"; exit 1; }
[ "$(exists "research/ma-$MA_OWNER/releases/$R/")" = 0 ] || { echo "refused: $R was already built: use a new name"; exit 1; }
cd "$CODE"
# shellcheck disable=SC2086
"$MA_PY" agent_checks.py "$MA_HOME/chk" "$MA_HOME/ver/agent_$R.jsonl" $SETS
"$MA_PY" calibrate.py "$LAB" "$MA_HOME/ver/cal_$R.json" "$MA_HOME/ver/agent_$R.jsonl"
PREV="${PREV:-$(ls -t "$MA_HOME"/results/*_sample.jsonl | head -1)}"; echo "'none' is measured with $PREV"
"$MA_PY" eval/size_and_none.py "$LAB" "$MA_HOME/ver/agent_$R.jsonl" "$MA_HOME/ver/cal_$R.json" "$PREV"
aws s3 cp --only-show-errors "$MA_HOME/ver/agent_$R.jsonl" "$U/checks.jsonl"
aws s3 cp --only-show-errors "$MA_HOME/ver/cal_$R.json" "$U/cal.json"
aws s3 cp --only-show-errors "$MA_HOME/cand/m020_50.jsonl" "$U/pointers.jsonl"
aws s3 cp --only-show-errors "$MA_HOME/cand/first.jsonl" "$U/first.jsonl"
aws s3 cp --only-show-errors "$MA_HOME/labels/sample_ids.txt" "$U/sample_ids.txt"
"$OPS/push.sh" > /dev/null
T=$(mktemp); cat > "$T" <<X
set -e
test -f /nvme/RESTORED || { echo "the server is not ready: run ops/box_restore.sh and wait for /nvme/RESTORED"; exit 1; }
rm -rf /nvme/rel/$R; mkdir -p /nvme/up/$R-$STAMP && cd /nvme/up/$R-$STAMP && aws s3 cp --only-show-errors --recursive $U/ . && cd /nvme/code
I=/nvme/up/$R-$STAMP; PY=/nvme/env/bin/python
\$PY assemble.py --base /nvme/base --photos /nvme/out/photos-all.jsonl --first \$I/first.jsonl --verify \$I/checks.jsonl --pointers \$I/pointers.jsonl --model \$I/cal.json --out \$I/results.jsonl --method "Claude first look, then a close-up check"
PYTHONPATH=/nvme/common \$PY build_release.py --base /nvme/base --out /nvme/rel/$R --photos /nvme/out/photos-all.jsonl --packs /nvme/out/allpk --photos-folder photos-v1 --results \$I/results.jsonl --release $R 2>&1 | tail -1
for f in assessor.sqlite manifest.json; do aws s3 cp --only-show-errors /nvme/rel/$R/\$f $WORK/releases/$R/\$f; done
grep -F -f \$I/sample_ids.txt \$I/results.jsonl > \$I/sample.jsonl
aws s3 cp --only-show-errors \$I/sample.jsonl $U/out/sample.jsonl; aws s3 cp --only-show-errors \$I/results.jsonl $U/out/results.jsonl
X
"$OPS/ssm.sh" -t 900 "$T"; rm -f "$T"
aws s3 cp --only-show-errors "$U/out/sample.jsonl" "$MA_HOME/results/${R}_sample.jsonl"
cd eval
"$MA_PY" pred_from_results.py "$MA_HOME/results/${R}_sample.jsonl" "$MA_HOME/ver/pred_$R.jsonl"
"$MA_PY" score.py "$LAB" "$MA_HOME/ver/pred_$R.jsonl" --split dev --min 60
[ "${PUBLISH:-0}" = 1 ] || { echo "built, not published. Publish it with: ops/publish.sh $R"; exit 0; }
"$OPS/publish.sh" "$R"
