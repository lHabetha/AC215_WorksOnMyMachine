"""check_ids.py <MA_HOME> <candidates.jsonl>: stop when a candidate id is not unique or was used by an earlier set.

Ids start at 0 in every run of fused_pointers.py. On 29 Nov 2026, 22 ids of a new set would have clashed with old
ones, and their checks would have been mixed up. Give a new set its own prefix in that case.
"""

import json
import sys
from pathlib import Path

home, cands = Path(sys.argv[1]), Path(sys.argv[2])
ids = [json.loads(x)["id"] for x in cands.read_text().splitlines() if x]
old = {}
for f in home.glob("chk/chk_*/items.jsonl"):
    for x in f.read_text().splitlines():
        old[json.loads(x)["id"]] = f.parent.name
clash = [i for i in ids if i in old]
if len(set(ids)) != len(ids) or clash:
    sys.exit(f"{len(ids) - len(set(ids))} double ids, {len(clash)} used before, e.g. {[(i, old[i]) for i in clash[:3]]}")
print(f"{len(ids)} candidates, all ids new")
