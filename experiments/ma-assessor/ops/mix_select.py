"""mix_select.py <in.jsonl> <out.jsonl>: which model-mix pointers (fused_pointers.py --min 0.2) get a close-up check.

The cut-offs come from 3,779 checks on 29 Nov 2026 (sets p7 and p9): how often each kind and score became "likely".
Additions stay at 15 to 20 % below a score of 0.5, paving and buildings get much better with the score.
"""

import json
import sys
from collections import Counter
from pathlib import Path

CUT = {"pool": 0.2, "deck": 0.2, "new_building": 0.2, "outbuilding": 0.4, "addition": 0.3, "paving": 0.6, "solar": 0.4}

rows = [json.loads(x) for x in Path(sys.argv[1]).read_text().splitlines() if x]
keep = [r for r in rows if r["score"] >= CUT.get(r["kind"], 0.5)]
Path(sys.argv[2]).write_text("".join(json.dumps(r) + "\n" for r in keep))
print(len(rows), "->", len(keep), dict(Counter(r["kind"] for r in keep)))
