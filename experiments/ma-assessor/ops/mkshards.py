"""mkshards.py <MA_HOME> <CHECK.md> <set> <sheets per agent>: one task file per agent (see README.md)."""

import json
import sys
from pathlib import Path

home, check, name, per = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3], int(sys.argv[4])
chk = home / "chk"
items = [json.loads(x) for x in (chk / f"chk_{name}/items.jsonl").read_text().splitlines() if x]
sheets = sorted({i["sheet"] for i in items})
(chk / "shards").mkdir(parents=True, exist_ok=True)
for s in range(0, len(sheets), per):
    part = sheets[s : s + per]
    rows, t = sum(i["sheet"] in part for i in items), f"{name}.{s // per:02d}"
    (chk / f"shards/{t}.md").write_text(f"""Check {rows} candidates on {len(part)} sheets. Accuracy matters more than speed.

1. Read {check} completely and follow it exactly.
2. Open EVERY sheet below yourself with the Read tool, one at a time, and judge each row by looking. When a row is hard,
   crop and enlarge that row (Pillow) and look again. Keep every helper file ONLY in {chk}/work/{t}/ (make it first).
   Other agents work at the same time, so never use shared temp names. No difference algorithms, no scripts that
   decide, no other agents.
3. After each sheet append its JSON lines to {chk}/out/{t}.jsonl (if the file has lines already, go on with the
   missing rows). Copy each id exactly from the sheet's black bar.
4. Open nothing else: no labels, no other outputs, nothing in ver/, vlm/ or labels/, no web.
5. At the end check that the file has {rows} lines, one per row, all valid JSON, with ids as in
   {chk}/chk_{name}/items.jsonl (look up only "sheet", "row" and "id" there). Answer with only the counts per verdict.

Sheets:
""" + "".join(f"{chk}/chk_{name}/{x}.jpg\n" for x in part))  # fmt: skip
print(f"{name}: {len(items)} rows, {-(-len(sheets) // per)} tasks in {chk}/shards/")
