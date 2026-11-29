"""Integrity of the raw label files: each shard file holds exactly its own pictures, once, signed by its own pass, in the
right format; and no two passes share word-for-word text (a sign that one wrote into the other's file).

    python check_labels.py <labels dir>
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

KINDS = {"new_building", "addition", "outbuilding", "pool", "deck", "solar", "paving", "dock", "demolition",
         "site_work", "other"}  # fmt: skip


def main(root: str) -> int:
    d, bad, texts, done, todo = Path(root), [], {}, 0, 0
    for s in sorted((d / "shards").glob("lab_*.md")):
        name = s.stem
        who = name.split(".")[1]
        want = re.findall(r"/([A-Z]_\d+_\d+)_(\d+)\.jpg$", s.read_text(), re.M)
        f = d / "out" / f"{name}.jsonl"
        rows = []
        for i, line in enumerate(f.read_text().splitlines() if f.exists() else []):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                bad.append(f"{name}:{i + 1} is not JSON")
        keys = Counter((r["parcel_id"], str(r["view"])) for r in rows)
        bad += [f"{name}: foreign picture {k}" for k in keys if k not in set(want)]
        bad += [f"{name}: {k} {n} times" for k, n in keys.items() if n > 1]
        for r in rows:
            k = f"{name} {r['parcel_id']}"
            if r.get("by") != who:
                bad.append(f"{k}: signed {r.get('by')}")
            if r["verdict"] not in ("change", "none", "unclear"):
                bad.append(f"{k}: verdict {r['verdict']}")
            sure = any(c.get("sure") for c in r["changes"])
            if (r["verdict"] == "change") != sure:
                bad.append(f"{k}: verdict {r['verdict']} but sure={sure}")
            for c in r["changes"]:
                w = c.get("where") or []
                if c["kind"] not in KINDS or not isinstance(c.get("sure"), bool):
                    bad.append(f"{k}: kind/sure {c['kind']} {c.get('sure')}")
                if len(w) < 3 or any(len(p) != 2 or not all(-20 <= v <= 1020 for v in p) for p in w):
                    bad.append(f"{k}: outline {w}")
                texts.setdefault(c["what"].strip().lower(), set()).add((who, r["parcel_id"]))
            if len(r.get("note") or "") > 40:
                texts.setdefault(r["note"].strip().lower(), set()).add((who, r["parcel_id"]))
        done, todo = done + len(rows), todo + len(want)
    shared = [t for t, w in texts.items() if len(t) > 40 and len({x[0] for x in w}) > 1]
    print(f"{done} of {todo} labels; {len(bad)} problems; {len(shared)} long texts that both passes share")
    print("\n".join(bad[:40] + [f"shared: {t[:100]}" for t in shared[:10]]))
    return 1 if bad or shared else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
