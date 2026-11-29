#!/usr/bin/env bash
# sheets.sh <set, e.g. n1> <candidates.jsonl> [sheets per agent, default 36]: make close-up sheets on your server, copy them to
# $MA_HOME/chk/chk_<set>/ and write one task per agent to $MA_HOME/chk/shards/<set>.NN.md. Use a new set name every time.
source "$(dirname "$0")/env.sh"
N=$1 C=$2 PER=${3:-36}
[[ "$N" =~ ^[a-z][a-z0-9]{0,11}$ ]] || { echo "set name: small letters and digits"; exit 1; }
[ ! -e "$MA_HOME/chk/chk_$N" ] || { echo "chk_$N exists: use a new set name"; exit 1; }
"$MA_PY" "$OPS/check_ids.py" "$MA_HOME" "$C"
K="$WORK/up/chk-$N-$STAMP"
aws s3 cp --only-show-errors "$C" "$K/c.jsonl"
T=$(mktemp); cat > "$T" <<X
set -e
test -f /nvme/READY && test -f /nvme/RESTORED || { echo "the server is not ready: run ops/box.sh wait, then ops/box_restore.sh, and wait for /nvme/RESTORED"; exit 1; }
aws s3 cp --only-show-errors $K/c.jsonl /nvme/out/c_$N.jsonl; cd /nvme/code; test ! -e /nvme/out/chk_$N
PYTHONPATH=/nvme/common /nvme/env/bin/python check_sheets.py /nvme/out/c_$N.jsonl /nvme/out/chk_$N > /nvme/out/chk_$N.log 2>&1 || { tail -8 /nvme/out/chk_$N.log; exit 1; }
tail -1 /nvme/out/chk_$N.log; tar -C /nvme/out -cf /nvme/out/chk_$N.tar chk_$N; aws s3 cp --only-show-errors /nvme/out/chk_$N.tar $K/chk.tar
X
"$OPS/ssm.sh" -t 900 "$T"; rm -f "$T"
mkdir -p "$MA_HOME/chk/out" "$MA_HOME/chk/work"
aws s3 cp --only-show-errors "$K/chk.tar" "$MA_HOME/chk/chk_$N.tar"
tar -C "$MA_HOME/chk" -xf "$MA_HOME/chk/chk_$N.tar"; rm "$MA_HOME/chk/chk_$N.tar"
"$MA_PY" "$OPS/mkshards.py" "$MA_HOME" "$OPS/CHECK.md" "$N" "$PER"
