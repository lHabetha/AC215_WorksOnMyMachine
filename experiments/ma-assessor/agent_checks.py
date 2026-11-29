"""The close-up checks made by Claude agents on contact sheets (check_sheets.py) -> the format of verify.py's output,
after checking every line: known id, right sheet and row, valid values, no doubles, nothing missing.

    python agent_checks.py <chk dir, e.g. ma-data/chk> <out.jsonl> p1 [p2 ...]
"""

import json
import sys
from collections import Counter
from pathlib import Path

from verify import WHY_NOT
from vlm import KINDS


def main(root: str, out: str, *sets: str) -> int:
    d = Path(root)
    bad: list[str] = []
    rows: dict[str, dict] = {}
    items: dict[str, dict] = {}
    for s in sets:
        items |= {i["id"]: i for i in map(json.loads, open(d / f"chk_{s}" / "items.jsonl"))}
        for f in sorted((d / "out").glob(f"{s}.*.jsonl")):
            for n, line in enumerate(f.read_text().splitlines(), 1):
                if not line.strip():
                    continue
                w = f"{f.name}:{n}"
                try:
                    r = json.loads(line)
                except ValueError:
                    bad.append(f"{w}: not JSON")
                    continue
                it = items.get(r.get("id"))
                if it is None:
                    bad.append(f"{w}: unknown id {r.get('id')}")
                    continue
                if r["id"] in rows:
                    bad.append(f"{w}: {r['id']} twice")
                    continue
                if (r.get("sheet"), int(r.get("row", 0))) != (it["sheet"], it["row"]):
                    bad.append(f"{w}: {r['id']} is on {it['sheet']} row {it['row']}, not {r.get('sheet')} {r.get('row')}")
                c, o = r.get("certainty"), r.get("outline") or []
                if not r.get("kind") and r.get("verdict") in WHY_NOT and r["verdict"] != "real_change":
                    r["kind"] = "other"  # a rejected row needs no kind; a confirmed one does
                if r.get("verdict") not in WHY_NOT or r.get("kind") not in KINDS:
                    bad.append(f"{w}: verdict/kind {r.get('verdict')} {r.get('kind')}")
                    continue
                if not isinstance(c, int) or not 0 <= c <= 100:
                    bad.append(f"{w}: certainty {c}")
                    continue
                if any(len(p) != 2 or not all(-30 <= v <= 1030 for v in p) for p in o) or (o and len(o) < 3):
                    bad.append(f"{w}: outline {o}")
                    o = []
                if r["verdict"] == "real_change" and not o:
                    bad.append(f"{w}: {r['id']} is a real change without an outline")
                ans = {"in_2023": r.get("before", ""), "in_2025": r.get("after", ""), "against": "",
                       "verdict": r["verdict"], "certainty": c, "kind": r["kind"], "label": r.get("label", ""),
                       "summary": r.get("summary", ""), "outline": o}  # fmt: skip
                rows[r["id"]] = {"id": r["id"], "cand": it["cand"], "bounds": it["bounds"], "answer": ans,
                                 "model": "claude-opus-5-5 (agent, contact sheet)"}  # fmt: skip
    missing = [i for i in items if i not in rows]
    with open(out, "w") as f:
        for r in rows.values():
            f.write(json.dumps(r) + "\n")
    print(f"{len(rows)} of {len(items)} candidates, {len(missing)} missing, {len(bad)} problems")
    print("\n".join(bad[:25]))
    print("verdicts", dict(Counter(r["answer"]["verdict"] for r in rows.values())))
    real = [r for r in rows.values() if r["answer"]["verdict"] == "real_change"]
    print("real, by kind", dict(Counter(r["answer"]["kind"] for r in real)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
