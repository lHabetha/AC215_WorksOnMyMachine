"""A blind test for a person: judge photo pairs first, then compare with what the tool says.

    python blind_test.py make <out dir> [--per-group 20] [--seed 1] [--town Barnstable] [--release ma-...] [--db FILE]
    python blind_test.py score <out dir> <answers.json>

`make` draws random properties from a release (never one of the 700 labelled ones), downloads their photos and writes
`index.html`. The page shows only the two photos and the property line. The tool's answers are in `key.json`: do not
open it, and do not look the properties up in the app, before you have judged them. Open `index.html`, answer, and
click "Save answers". `score` then compares, and lists every disagreement with a link to dev.

Four groups of the same size, in random order: likely (whole property checked), likely (spot check only), possible, and
no visible change. The shares are per group. This is not a recall test, but the "no visible change" group shows how
often the tool misses a change there. Needs Python 3.12 or newer and the AWS CLI with read access to the data bucket.
"""

import argparse
import html
import json
import math
import os
import random
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
BUCKET = "earthgrep-data-094028239533-usw2"
ROOT = "massgis/assessor"
ACCOUNT = "094028239533"
GROUPS = {
    "likely_whole": "r.status = 'changed' AND r.method LIKE 'Claude first look%'",
    "likely_spot": "r.status = 'changed' AND r.method NOT LIKE 'Claude first look%'",
    "possible": "r.status = 'unsure'",
    "none": "r.status = 'none'",
}
TITLE = {
    "likely_whole": "Likely change, whole property checked",
    "likely_spot": "Likely change, spot check only",
    "possible": "Possible change",
    "none": "No visible change",
}


def aws(*args: str) -> str:
    env = {**os.environ, "AWS_REGION": "us-west-2", "AWS_PAGER": ""}
    env.setdefault("AWS_PROFILE", "earthgrep")
    r = subprocess.run(["aws", *args], capture_output=True, text=True, env=env, check=False)
    if r.returncode:
        raise SystemExit(f"aws {' '.join(args[:2])} failed: {r.stderr.strip()[:400]}")
    return r.stdout.strip()


def dev_release() -> str:
    text = (REPO / "infra/aws/app/dev.env").read_text()
    m = re.search(r"^EARTHGREP_ASSESSOR_S3=.*/([^/\s]+)/\s*$", text, re.M)
    if not m:
        raise SystemExit("no release in infra/aws/app/dev.env: pass --release")
    return m[1]


def make(a: argparse.Namespace) -> None:
    out: Path = a.out
    if (out / "key.json").exists():
        raise SystemExit(f"{out} already holds a test: use a new folder")
    if aws("sts", "get-caller-identity", "--query", "Account", "--output", "text") != ACCOUNT:
        raise SystemExit("wrong AWS account: set AWS_PROFILE to your Earthgrep profile")
    release = a.release or dev_release()
    (out / "photos").mkdir(parents=True, exist_ok=True)
    db = a.db or out / f"{release}.sqlite"
    if not db.exists():
        print(f"downloading {release} (about 240 MB) ...", flush=True)
        part = db.with_suffix(".part")
        aws("s3", "cp", "--only-show-errors", f"s3://{BUCKET}/{ROOT}/{release}/assessor.sqlite", str(part))
        part.replace(db)
    manifest = json.loads(aws("s3", "cp", f"s3://{BUCKET}/{ROOT}/{release}/manifest.json", "-"))
    folder = f"{ROOT}/{manifest.get('photos_folder') or release}"
    seen = {json.loads(x)["parcel_id"] for x in (HERE / "labels/final.jsonl").read_text().splitlines() if x}
    con = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rng, key, items = random.Random(a.seed), {}, []
    for group, where in GROUPS.items():
        args = [a.town] if a.town else []
        ids = [
            r["id"]
            for r in con.execute(
                f"SELECT p.id FROM parcel p JOIN result r ON r.parcel_id = p.id WHERE {where}"
                f"{' AND p.town = ?' if a.town else ''} ORDER BY p.id",
                args,
            )
            if r["id"] not in seen
        ]
        pick = rng.sample(ids, min(a.per_group, len(ids)))
        print(f"{TITLE[group]}: {len(pick)} of {len(ids)}", flush=True)
        for pid in pick:
            p = con.execute("SELECT address, town FROM parcel WHERE id = ?", (pid,)).fetchone()
            r = con.execute("SELECT summary, confidence FROM result WHERE parcel_id = ?", (pid,)).fetchone()
            key[pid] = {"group": group, "address": f"{p['address']}, {p['town']}", **dict(r)}
            items.append(pid)
    rng.shuffle(items)
    blocks = []
    for n, pid in enumerate(items, 1):
        views = con.execute("SELECT * FROM photo WHERE parcel_id = ? ORDER BY view", (pid,)).fetchall()
        pics = []
        for v in views:
            rings = json.loads(v["outline"])
            path = " ".join("M" + " L".join(f"{x:.5f} {y:.5f}" for x, y in ring) + " Z" for ring in rings)
            width = v["east"] - v["west"]
            for year, k in (("Spring 2023", "before"), ("Spring 2025", "after")):
                name = f"photos/{n:03d}_{v['view']}_{k}.jpg"
                off, size = v[f"{k}_off"], v[f"{k}_len"]
                if not (out / name).exists():
                    aws("s3api", "get-object", "--bucket", BUCKET, "--key", f"{folder}/{v[f'{k}_pack']}", "--range",
                        f"bytes={off}-{off + size - 1}", str(out / name), "--query", "ContentLength")  # fmt: skip
                pics.append(
                    f'<figure><a href="{name}" target="_blank"><img src="{name}" loading="lazy" alt="{year}">'
                    f'<svg viewBox="0 0 1 1" preserveAspectRatio="none"><path d="{path}"/></svg></a>'
                    f"<figcaption>{year}, {width * 3.28084:.0f} ft wide</figcaption></figure>"
                )
        opts = "".join(
            f'<label><input type="radio" name="{html.escape(pid)}" value="{x}"> {t}</label>'
            for x, t in (("yes", "Yes, a change"), ("no", "No change"), ("unsure", "Cannot tell"))
        )
        blocks.append(
            f'<section data-id="{html.escape(pid)}"><h2>{n} of {len(items)}</h2><div class="pair">{"".join(pics)}</div>'
            f'<div class="q">{opts}<input type="text" placeholder="What changed? (optional)"></div></section>'
        )
        if n % 10 == 0:
            print(f"photos of {n} of {len(items)} properties", flush=True)
    meta = {"release": release, "seed": a.seed, "town": a.town, "per_group": a.per_group}
    test_id = f"{release}-{a.seed}-{a.town or 'all'}-{a.per_group}-{'-'.join(items[:2])}"
    page = PAGE.replace("__BLOCKS__", "\n".join(blocks)).replace("__ID__", json.dumps(test_id))
    (out / "index.html").write_text(page, encoding="utf-8")
    (out / "key.json").write_text(json.dumps({"meta": meta, "id": test_id, "key": key}, indent=1), encoding="utf-8")
    print(f"open {(out / 'index.html').resolve()}")


def wilson(k: int, n: int) -> str:
    """Share with its 90 % interval."""
    if not n:
        return "-"
    z, p = 1.645, k / n
    mid = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return f"{100 * p:.0f} % ({100 * max(mid - half, 0):.0f} to {100 * min(mid + half, 1):.0f} %)"


def score(a: argparse.Namespace) -> None:
    test = json.loads((a.out / "key.json").read_text(encoding="utf-8"))
    ans = json.loads(a.answers.read_text(encoding="utf-8"))
    if ans.get("id") != test["id"]:
        raise SystemExit("these answers belong to another test folder")
    given = ans["answers"]
    print(f"release {test['meta']['release']}. 'Cannot tell' is left out of the shares. Brackets: 90 % interval.\n")
    wrong = []
    for group in GROUPS:
        rows = [(pid, k, given.get(pid, {})) for pid, k in test["key"].items() if k["group"] == group]
        c = {x: sum(g.get("change") == x for _, _, g in rows) for x in ("yes", "no", "unsure")}
        good = "no" if group == "none" else "yes"
        share = wilson(c[good], c["yes"] + c["no"])
        print(f"{TITLE[group]}: you agree on {share}")
        print(f"   you said: change {c['yes']}, no change {c['no']}, cannot tell {c['unsure']}, "
              f"not answered {len(rows) - sum(c.values())}")  # fmt: skip
        bad = "yes" if group == "none" else "no"
        wrong += [(group, pid, k, g) for pid, k, g in rows if g.get("change") == bad]
    print(f"\n{len(wrong)} disagreements (look at each again; a person can be wrong too):")
    for group, pid, k, g in wrong:
        print(f"- {TITLE[group]}: {k['address']} | tool: {k['summary']} | you: {g.get('note') or g['change']}")
        print(f"  https://dev.earthgrep.com/assessor/p/{pid}")


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Assessor blind test</title>
<meta name="viewport" content="width=device-width, initial-scale=1"><style>
:root { color-scheme: dark } body { margin: 0; background: #192129; color: #e8eef2; font: 16px/1.5 system-ui, sans-serif }
header { position: sticky; top: 0; z-index: 2; display: flex; gap: 16px; align-items: center; flex-wrap: wrap;
  padding: 12px 24px; background: #121920; border-bottom: 1px solid #34404b }
h1 { font-size: 18px; margin: 0; color: #34f56d } button { font: inherit; font-weight: 600; border: 0; border-radius: 6px;
  padding: 8px 14px; background: #34f56d; color: #10161b; cursor: pointer } main { max-width: 1500px; margin: auto; padding: 8px 24px }
section { padding: 20px 0; border-bottom: 1px solid #34404b } h2 { font-size: 15px; margin: 0 0 8px; color: #a9b7c2 }
.pair { display: grid; grid-template-columns: 1fr 1fr; gap: 10px } figure { margin: 0 } figure a { position: relative; display: block }
img { width: 100%; display: block } svg { position: absolute; inset: 0; width: 100%; height: 100%; overflow: visible }
path { fill: none; stroke: #ffd23f; stroke-width: 2px; vector-effect: non-scaling-stroke } figcaption { color: #a9b7c2; font-size: 14px }
.q { display: flex; gap: 18px; flex-wrap: wrap; align-items: center; margin-top: 10px } label { cursor: pointer; padding: 4px 0 }
input[type=text] { flex: 1; min-width: 220px; font: inherit; padding: 7px 10px; border-radius: 6px; border: 1px solid #4a5965;
  background: #121920; color: inherit } @media (max-width: 700px) { main { padding: 8px 12px } header { padding: 10px 12px } }
</style></head><body><header><h1>Blind test</h1><span id="count"></span><button id="save">Save answers</button></header><main>
<p>Did something <strong>lasting</strong> change inside the yellow line that could change the assessed value? Examples: a pool,
a bigger deck, porch or patio, a garage, shed or other outbuilding, an addition, a new or removed building, solar panels, a
new driveway. These do not count: shadows (they fall the opposite way in the two flights), roofs that lean another way,
plants, cars, boats, tents and furniture, and a new roof on the same building. Click a photo to open it large. Your
answers stay in this browser until you save them.</p>
__BLOCKS__</main><script>
const ID = __ID__, KEY = "blind:" + ID, all = [...document.querySelectorAll("section")];
let a = {}; try { a = JSON.parse(localStorage.getItem(KEY) || "{}") } catch {}
const keep = () => { try { localStorage.setItem(KEY, JSON.stringify(a)) } catch {} };
const count = () => { const n = all.filter(s => a[s.dataset.id]?.change).length;
  document.getElementById("count").textContent = `${n} of ${all.length} answered` };
for (const s of all) { const id = s.dataset.id, note = s.querySelector("input[type=text]"), r = [...s.querySelectorAll("input[type=radio]")];
  r.forEach(x => { x.checked = a[id]?.change === x.value; x.onchange = () => { a[id] = { ...a[id], change: x.value }; keep(); count() } });
  note.value = a[id]?.note || ""; note.oninput = () => { a[id] = { ...a[id], note: note.value }; keep() } }
document.getElementById("save").onclick = () => { const u = URL.createObjectURL(new Blob([JSON.stringify({ id: ID, answers: a }, null, 1)],
  { type: "application/json" })); const l = document.createElement("a"); l.href = u; l.download = "answers.json"; l.click();
  setTimeout(() => URL.revokeObjectURL(u), 1000) };
count();
</script></body></html>
"""


def main() -> None:
    ap = argparse.ArgumentParser(description="Blind test of the assessor results by a person")
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("out", type=Path)
    m.add_argument("--per-group", type=int, default=20)
    m.add_argument("--seed", type=int, default=1)
    m.add_argument("--town")
    m.add_argument("--release", help="default: the one that dev uses (infra/aws/app/dev.env)")
    m.add_argument("--db", type=Path, help="an assessor.sqlite of that release that is already here")
    s = sub.add_parser("score")
    s.add_argument("out", type=Path)
    s.add_argument("answers", type=Path)
    a = ap.parse_args()
    (make if a.cmd == "make" else score)(a)


if __name__ == "__main__":
    sys.exit(main())
