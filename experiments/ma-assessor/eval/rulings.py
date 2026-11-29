"""The third look at findings on which the two label passes do not agree (merge.py disputes).

    python rulings.py shards <labels dir> <sheets per shard>    after check_sheets.py made labels/rul_sheets from
                                                                disputes.jsonl: writes labels/rul_shards/*.md
    python rulings.py collect <labels dir>                      labels/rul_out/*.jsonl -> labels/rulings/r1.jsonl

The ruler sees the close-ups and what each labeller wrote, in a random order and without their names, but no method's
output. Outlines come back on the close-up's scale and are turned into the view's scale here.
"""

import json
import sys
from pathlib import Path

KINDS = {"new_building", "addition", "outbuilding", "pool", "deck", "solar", "paving", "dock", "demolition",
         "site_work", "other"}  # fmt: skip

BRIEF = """Settle {n} disputed labels of aerial photo pairs. This becomes the truth that every method is measured on: accuracy
is everything, speed is not.

1. Read {rules} completely. Its rules (what counts, the smallest sizes, the kinds, "unclear") decide.
2. Open EVERY sheet below yourself with the Read tool, one at a time. A row is: close-up 2023 | close-up 2025 |
   surroundings 2023 | surroundings 2025. Yellow = the parcel. Two careful labellers looked at the whole property; below is
   what each of them wrote about this spot ("nothing" = that one did not mention it). They are in random order. Either can
   be wrong, and so can both. Decide only from the photos. Zoom into the sheet (crop and enlarge) whenever it is not obvious.
   Keep helper files only in {d}/rul_work/{t}/ (make it first). No scripts that decide, no other agents.
3. Remember: the sun stood on opposite sides, 2023 is softer, roofs lean. New only if you can see that it was NOT there in
   2023. Hidden in shadow or under trees in 2023 and no way to tell = unsure.
4. Append one JSON line per row to {d}/rul_out/{t}.jsonl (go on with the missing rows if it has lines):
   {{"id": "D012", "real": "yes | unsure | no", "kind": "deck", "outline": [[310, 400], ...], "why": "max 20 words"}}
   `real` yes = you would tell an assessor to go and look and expect to be right 9 times out of 10. `kind` from the rules.
   `outline`: 3 to 12 points round the changed part only, on the 0 to 1000 scale of the 2025 close-up (2023 for a
   demolition); [] when the answer is no, or when the part runs out of the close-up.
5. Open nothing else (no label files, nothing in ma-data/vlm, ver, cand or chk, no web). At the end check that there are {n} valid
   lines. Answer with only the counts of yes / unsure / no.

What the two labellers wrote:
{claims}

Sheets:
{sheets}
"""


def say(c: dict | None) -> str:
    return f"{c['kind']}{'' if c['sure'] else ' (not sure)'}: {c['what']}" if c else "nothing"


def shards(d: Path, per: int) -> None:
    items = [json.loads(x) for x in open(d / "rul_sheets/items.jsonl")]
    for x in ("rul_shards", "rul_out", "rul_work", "rulings"):
        (d / x).mkdir(exist_ok=True)
    sheets = sorted({i["sheet"] for i in items})
    rules = Path(__file__).resolve().parent / "LABELING.md"
    for s in range(0, len(sheets), per):
        part = sheets[s : s + per]
        mine = [i for i in items if i["sheet"] in part]
        t = f"r.{s // per:02d}"
        claims = "\n".join(
            f"- {i['sheet']} row {i['row']}, {i['id']}: A) {say(i['cand']['claims'][0])}  B) {say(i['cand']['claims'][1])}"
            for i in mine
        )
        text = BRIEF.format(n=len(mine), rules=rules, d=d, t=t, claims=claims,
                            sheets="\n".join(f"{d}/rul_sheets/{x}.jpg" for x in part))  # fmt: skip
        (d / "rul_shards" / f"{t}.md").write_text(text)
    print(len(items), "disputes,", -(-len(sheets) // per), "shards")


def collect(d: Path) -> int:
    items = {i["id"]: i for i in map(json.loads, open(d / "rul_sheets/items.jsonl"))}
    views = {}
    for s in ("lab_random", "lab_enrich"):
        for r in map(json.loads, open(d / s / "items.jsonl")):
            views[(r["parcel_id"], r["view"])] = r["bounds"]
    bad, out = [], {}
    for f in sorted((d / "rul_out").glob("*.jsonl")):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if not line.strip():
                continue
            r = json.loads(line)
            it = items.get(r.get("id"))
            if it is None or r["id"] in out:
                bad.append(f"{f.name}:{n}: unknown or double id {r.get('id')}")
                continue
            o = r.get("outline") or []
            if r.get("real") not in ("yes", "unsure", "no") or (r["real"] != "no" and r.get("kind") not in KINDS):
                bad.append(f"{f.name}:{n}: {r['id']} real/kind {r.get('real')} {r.get('kind')}")
                continue
            where = None
            if len(o) >= 3 and r["real"] != "no":
                l, b, rr, t = it["bounds"]
                vl, vb, vr, vt = views[(it["cand"]["parcel_id"], it["cand"]["view"])]
                where = [[round((l + x / 1000 * (rr - l) - vl) / (vr - vl) * 1000, 1),
                          round((vt - (t - y / 1000 * (t - b))) / (vt - vb) * 1000, 1)] for x, y in o]  # fmt: skip
            out[r["id"]] = {"id": r["id"], "real": r["real"], "kind": r.get("kind") or "other", "where": where,
                            "why": r.get("why", "")}  # fmt: skip
    (d / "rulings/r1.jsonl").write_text("".join(json.dumps(x) + "\n" for x in out.values()))
    print(f"{len(out)} of {len(items)} rulings, {len(bad)} problems")
    print("\n".join(bad[:20]))
    return 1 if bad or len(out) < len(items) else 0


if __name__ == "__main__":
    root = Path(sys.argv[2])
    sys.exit(collect(root) if sys.argv[1] == "collect" else shards(root, int(sys.argv[3])))
