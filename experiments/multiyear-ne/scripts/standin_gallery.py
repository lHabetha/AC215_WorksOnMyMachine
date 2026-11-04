"""NAIP photos of the sites where exact and keyframe + 2025 query disagree, for the one-year solar searches (plan §4.1).

    uv run python scripts/standin_gallery.py fetch [--t 0.05]    # on the VM -> $EG_WORK/standin-gallery-<run_id>.json
    uv run python scripts/standin_gallery.py page <json> [verdicts.json] [out.html]

standin_query.py measured overlap with the exact answer, which is not the goal: the goal is sites that were solar
farms in the query year. This draws the NAIP photos (2018 and 2021 campaigns, the two nearest 2018-2019) of every site
only one of the two lists has, plus a sample of the sites both have, so the lists can be judged by eye. Each keyframe
site says whether its best cell was scored on its stored year-Y vector or on its 2025 stand-in (the cells the 2025
query scores). verdicts.json ({"<query>|<lon>,<lat>": "solar" | "not" | "unclear"}) adds a by-eye verdict to the cards.
"""

import argparse
import html
import json
import math
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

CHIPS = (2018, 2021)
BOTH_SAMPLE = 8
MERGE_M = 120.0


def near(a: dict, B: list[dict]) -> bool:
    return any(math.hypot((a["lon"] - b["lon"]) * 111e3 * math.cos(math.radians(a["lat"])),
                          (a["lat"] - b["lat"]) * 111e3) < MERGE_M for b in B)  # fmt: skip


def fetch(t: float) -> None:
    from standin_query import YEAR_QUERIES, K

    from earthgrep.runlog import run
    from multiyear_ne import tryit
    from multiyear_ne.gallery import chip, year_index
    from multiyear_ne.layers import WORK

    kf = tryit.matched("keyframe")
    idxs = {y: year_index(tryit.NAIP_PARTS, y) for y in CHIPS}
    with run() as run_id:
        out: dict = {"run_id": run_id, "t": t, "k": K, "chips": CHIPS, "queries": []}
        for name, q in (x for x in YEAR_QUERIES if x[1]["concept"] in ("solar", "osm") and "olar" in x[0]):
            y = q["year_from"]
            ex = tryit.run_query(tryit.QueryIn(**q, k=K, storage="exact"))["sites"]
            kk = tryit.run_query(tryit.QueryIn(**q, k=K, storage="keyframe", key_query=True))["sites"]
            for s in kk:
                k = np.asarray(kf.kept[(s["region"], y)])
                i = int(np.searchsorted(k, np.uint64(s["cell"])))
                s["stored"] = bool(i < len(k) and k[i] == np.uint64(s["cell"]))
            groups = {
                "exact_only": [s for s in ex if not near(s, kk)],
                "key_only": [s for s in kk if not near(s, ex)],
                "both": [s for s in ex if near(s, kk)][:BOTH_SAMPLE],
            }
            with ThreadPoolExecutor(16) as pool:
                for g in groups.values():
                    got = pool.map(lambda s: [chip(idxs[c], s["lon"], s["lat"]) for c in CHIPS], g)
                    for s, ch in zip(g, got, strict=True):
                        s["chips"] = [{"year": c, "src": src, "when": w} for c, (src, w) in zip(CHIPS, ch, strict=True)]
            out["queries"].append({"name": name, "query": q, "n_exact": len(ex), "n_key": len(kk),
                                   "n_both": sum(near(s, kk) for s in ex), "groups": groups})  # fmt: skip
            print(name, {g: len(v) for g, v in groups.items()}, flush=True)
        path = WORK / f"standin-gallery-{run_id}.json"
        path.write_text(json.dumps(out, default=float))
        print(path)


GROUP_TITLES = {
    "exact_only": "Only in the exact answer",
    "key_only": "Only in keyframe + 2025 query",
    "both": "In both (sample)",
}
VERDICT_TEXT = {"solar": "solar", "not": "not solar", "unclear": "unclear"}
LEDE = """One-year solar searches on New England, top 50 sites each, from the exact answer (every cell's own
vector for that year) and from the per-year keyframe at t = {t}, where cells with no stored vector for the year stand
in with their 2025 vector and are scored by a query built from the same examples' 2025 vectors. Each card shows the
NAIP photos of the 2018 and 2021 campaigns; the yellow square is the site's best 40 m cell, each photo 240 m across.
Sites in only one list are shown in full, shared sites as a sample."""


def key_of(qname: str, s: dict) -> str:
    return f"{qname}|{s['lon']:.6f},{s['lat']:.6f}"


def card(qname: str, s: dict, verdicts: dict, vt: dict = VERDICT_TEXT) -> str:
    figs = "".join(
        f'<figure><img src="{c["src"]}" alt="NAIP {c["year"]}" width="240" height="240" loading="lazy">'
        f"<figcaption>NAIP {html.escape(c['when'])}</figcaption></figure>"
        if c["src"]
        else f'<figure><div class="missing">{html.escape(c["when"])}</div><figcaption>NAIP {c["year"]}</figcaption>'
        "</figure>"
        for c in s["chips"]
    )
    score = f"score {s['similarity']:.3f}" if "similarity" in s else f"change {s.get('change', 0):+.3f}"
    tags = [f"rank {s['rank']}", score]
    if isinstance(s.get("stored"), dict):  # change: per year, own vector or 2025 stand-in
        tags.append(", ".join(f"{y} {'own' if own else 'stand-in'}" for y, own in s["stored"].items()))
    elif "stored" in s:
        tags.append("own-year vector" if s["stored"] else "2025 stand-in")
    if s.get("uspvdb_year"):
        tags.append(f"USPVDB {s['uspvdb_year']}")
    v = verdicts.get(key_of(qname, s))
    badge = f'<span class="v v-{v}">{vt[v]}</span>' if v else ""
    maps = f"https://www.google.com/maps/@{s['lat']:.6f},{s['lon']:.6f},250m/data=!3m1!1e3"
    return (f'<article class="card"><div class="strip">{figs}</div><p class="meta">{badge}'
            f'{" · ".join(html.escape(x) for x in tags)} · {html.escape(s["region"][3:])} · '
            f'<a href="{maps}" target="_blank" rel="noopener">{s["lat"]:.4f}, {s["lon"]:.4f}</a>'
            "</p></article>")  # fmt: skip


def tally(qname: str, sites: list[dict], verdicts: dict, vt: dict = VERDICT_TEXT) -> str:
    c = Counter(verdicts.get(key_of(qname, s)) for s in sites)
    if not any(c[k] for k in vt):
        return ""
    return " · ".join(f"{c[k]} {vt[k]}" for k in vt)


def page(data: dict, verdicts: dict) -> str:
    """data may carry "texts" (title, h1, lede, key_label, yes, verdicts) for pages other than the solar check."""
    tx = {"title": "Stand-in Solar Check", "h1": "Do the stand-in sites show solar farms?", "lede": LEDE,
          "key_label": "Keyframe + 2025 query", "yes": "solar", "verdicts": VERDICT_TEXT}  # fmt: skip
    tx |= data.get("texts", {})
    vt = tx["verdicts"]
    titles = GROUP_TITLES | {"key_only": f"Only in {tx['key_label'][0].lower()}{tx['key_label'][1:]}"}
    sections, rows = [], []
    for q in data["queries"]:
        y = q["query"]["year_from"]
        yb = q["query"]["year_to"]
        parts = []
        for g, title in titles.items():
            sites = q["groups"][g]
            t = tally(q["name"], sites, verdicts, vt)
            parts.append(f'<section class="group"><h3>{title} <span class="n">{len(sites)}</span></h3>'
                         + (f'<p class="tally">By eye: {t}</p>' if t else "")
                         + f'<div class="grid">{"".join(card(q["name"], s, verdicts, vt) for s in sites)}</div>'
                         "</section>")  # fmt: skip
        if verdicts:
            ce, ck = (
                Counter(verdicts.get(key_of(q["name"], s)) for s in q["groups"][g]) for g in ("exact_only", "key_only")
            )
            rows.append(f"<tr><td>{html.escape(q['name'])}</td><td>{q['n_both']}</td><td>{ce['solar']} of "
                        f"{len(q['groups']['exact_only'])}</td><td>{ck['solar']} of {len(q['groups']['key_only'])}</td>"
                        "</tr>")  # fmt: skip
        when = f"Query year {y}" if y == yb else f"Years {y} → {yb}"
        sections.append(f'<section class="query"><h2>{html.escape(q["name"])}</h2><p class="note">{when}. '
                        f"Both lists hold {q['n_both']} of their {q['n_exact']} sites in common (within 120 m).</p>"
                        + "".join(parts) + "</section>")  # fmt: skip
    summary = ""
    if rows:
        summary = ('<div class="tablewrap"><table><thead><tr><th>Query</th><th>Shared sites</th><th>Exact only: '
                   f"{tx['yes']} by eye</th><th>{tx['key_label']} only: {tx['yes']} by eye</th></tr></thead><tbody>"
                   + "".join(rows) + "</tbody></table></div>")  # fmt: skip
    return PAGE.format(run=data["run_id"], title=tx["title"], h1=tx["h1"], lede=tx["lede"].format(t=data["t"]),
                       summary=summary, sections="\n".join(sections))  # fmt: skip


PAGE = """<title>{title}</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;600&family=IBM+Plex+Sans:wght@400;600&family=Source+Serif+4:wght@600&display=swap">
<style>
:root {{ --bg: #f4f5f1; --panel: #fff; --ink: #161a17; --ink2: #545b55; --line: #dde2da; --accent: #1f5f8b;
  --yes: #1d6b3a; --yes-bg: #dcefe2; --no: #9a3412; --no-bg: #fbe4d8; --mid: #6b5a12; --mid-bg: #f3ecc8;
  --display: "Source Serif 4", Georgia, serif; --body: "IBM Plex Sans", Arial, sans-serif;
  --mono: "IBM Plex Mono", Menlo, monospace; }}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{ --bg: #121513; --panel: #1b1f1c;
  --ink: #e9ece7; --ink2: #a6ada6; --line: #2c322d; --accent: #7fb6dc; --yes: #8fdcaa; --yes-bg: #173523;
  --no: #f7a77d; --no-bg: #3c1f12; --mid: #e6d27a; --mid-bg: #332c10; color-scheme: dark; }} }}
:root[data-theme="dark"] {{ --bg: #121513; --panel: #1b1f1c; --ink: #e9ece7; --ink2: #a6ada6; --line: #2c322d;
  --accent: #7fb6dc; --yes: #8fdcaa; --yes-bg: #173523; --no: #f7a77d; --no-bg: #3c1f12; --mid: #e6d27a;
  --mid-bg: #332c10; color-scheme: dark; }}
body {{ background: var(--bg); color: var(--ink); font: 15px/1.5 var(--body); }}
main {{ max-width: 1240px; margin: 0 auto; padding-block: 32px 48px; display: grid; gap: 40px;
  padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px)); }}
h1 {{ font: 600 30px/1.15 var(--display); margin: 0; text-wrap: balance; }}
.lede {{ color: var(--ink2); max-width: 78ch; margin: 8px 0 0; }}
h2 {{ font: 600 23px/1.2 var(--display); margin: 0; text-wrap: balance; }}
h3 {{ font: 600 16px/1.3 var(--body); margin: 0 0 8px; }}
.n {{ font: 13px var(--mono); color: var(--ink2); }}
.note, .tally {{ color: var(--ink2); font-size: 13px; margin: 2px 0 10px; }}
.query {{ display: grid; gap: 22px; }}
.grid {{ display: grid; gap: 12px; grid-template-columns: repeat(auto-fill, minmax(min(100%, 380px), 1fr)); }}
.card {{ background: var(--panel); border: 1px solid var(--line); border-radius: 6px; padding: 8px; display: grid;
  gap: 6px; min-width: 0; }}
.strip {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px; }}
figure {{ margin: 0; min-width: 0; }}
img, .missing {{ width: 100%; height: auto; aspect-ratio: 1; display: block; border-radius: 3px; }}
.missing {{ background: var(--line); color: var(--ink2); display: grid; place-items: center; font-size: 12px; }}
figcaption {{ font: 12px var(--mono); color: var(--ink2); margin-top: 2px; }}
.meta {{ margin: 0; font-size: 12.5px; color: var(--ink2); }}
.v {{ font: 600 11px var(--mono); text-transform: uppercase; letter-spacing: .04em; padding: 1px 6px;
  border-radius: 3px; margin-right: 6px; }}
.v-solar {{ color: var(--yes); background: var(--yes-bg); }} .v-not {{ color: var(--no); background: var(--no-bg); }}
.v-unclear {{ color: var(--mid); background: var(--mid-bg); }}
a {{ color: var(--accent); }}
.tablewrap {{ overflow-x: auto; }}
table {{ border-collapse: collapse; font-size: 14px; min-width: 560px; }}
th, td {{ text-align: left; padding: 6px 12px 6px 0; border-bottom: 1px solid var(--line); }}
th {{ font-size: 12px; color: var(--ink2); font-weight: 600; letter-spacing: .03em; }}
td:not(:first-child) {{ font-variant-numeric: tabular-nums; }}
footer {{ color: var(--ink2); font-size: 12px; }}
</style>
<main>
<header><h1>{h1}</h1>
<p class="lede">{lede}</p></header>
{summary}
{sections}
<footer>Run {run}. The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind
(CC-BY 4.0). Photos: USDA NAIP (public domain), via the Planetary Computer. Solar registry: USPVDB (USGS/LBNL).</footer>
</main>
"""


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("step", choices=["fetch", "page"])
    p.add_argument("args", nargs="*")
    p.add_argument("--t", type=float, default=0.05)
    a = p.parse_args()
    if a.step == "fetch":
        sys.path.insert(0, str(Path(__file__).parent))
        fetch(a.t)
        return
    data = json.loads(Path(a.args[0]).read_text())
    verdicts = json.loads(Path(a.args[1]).read_text()) if len(a.args) > 1 else {}
    out = Path(a.args[2]) if len(a.args) > 2 else Path(a.args[0]).with_suffix(".html")
    out.write_text(page(data, verdicts))
    print(out)


if __name__ == "__main__":
    main()
