"""The demo queries (scripts/demo_queries.py) as one HTML page: per query the truth tally of the top 100 sites and the
top N with NAIP before / after chips (multiyear_ne.gallery.chip), each labelled with its registry truth.

    uv run python scripts/demo_page.py results/demo-<run_id>.json <naip partitions dir> out.html [--top 12]

Chips are embedded as data URIs, so the page stands alone. NAIP years per query: the newest campaign at or before
the first year and the newest overall (2023); Maine has no 2016 campaign, so 2018 stands in.
"""

import argparse
import html
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from multiyear_ne.gallery import PX, chip, year_index

NLCD = {
    11: "water", 12: "ice", 21: "developed, open space", 22: "developed, low", 23: "developed, medium",
    24: "developed, high", 31: "barren", 41: "deciduous forest", 42: "evergreen forest", 43: "mixed forest",
    52: "shrub", 71: "grassland", 81: "pasture / hay", 82: "crops", 90: "woody wetland", 95: "herbaceous wetland",
}  # fmt: skip
DEVELOPED = (22, 23, 24)
NAIP = {"solar-built": (2018, 2023), "farmland-to-solar": (2018, 2023), "forest-lost": (2018, 2023),
        "became-developed": (2016, 2023), "solar-2019": (2018, 2021)}  # fmt: skip
FALLBACK = {2016: 2018, 2023: 2021, 2018: 2021, 2021: 2023}
NOTES = {
    "solar-built": "The ranking finds new construction of every kind. In the earlier NAIP check of this query (plan "
    "§6.5), 9 of the top 40 were solar farms; the rest were new warehouses, parking lots, apartments and gravel pits, "
    "mostly on former forest. The agent's image check is what would remove them.",
    "farmland-to-solar": "The same query with one condition, farmland in 2018, which drops the forest clearings. In "
    "the earlier NAIP check (plan §6.10), 22 of the top 40 were solar farms, at least 4 of them missing from USPVDB.",
    "forest-lost": "Forest loss needs no help: almost every top site lost forest in Hansen. More cells passed the "
    "2020 forest line than the service compares (6 M), so only the 6 M most forest-like in 2020 were checked for loss. "
    "Losses in 2024 and 2025 do not show on NAIP 2023 yet.",
    "became-developed": "New housing, warehouses and roads on former forest and fields, checked against Annual NLCD.",
    "solar-2019": "One older layer, no change: a plain search of 2019. The examples come from inside Massachusetts, as "
    "the agent takes them, and are left out of the results.",
}


def verdict(q: dict, s: dict) -> tuple[str, str]:
    """(kind: good | warn | none, text) for a site against the query's truth."""
    a, b = q["years"][0], q["years"][-1]
    nl = s.get("nlcd") or {}
    cover = f"NLCD {a}: {NLCD.get(nl.get(str(a)), '?')}" if nl else ""
    if q["truth"] == "solar":
        st, y = s.get("uspvdb"), s.get("uspvdb_year")
        if st == "new":
            text = f"USPVDB solar farm, built {y}"
            if q["id"] == "farmland-to-solar":
                text += f" · {cover}"
            return "good", text
        if st == "older":
            return "warn", f"USPVDB solar farm built {y}, before {a}"
        if st == "dont_care":
            return "none", f"USPVDB solar farm built {y} (edge year)"
        return "none", f"not in USPVDB · {cover}" if cover else "not in USPVDB"
    if q["truth"] == "solar-year":
        st, y = s.get("uspvdb"), s.get("uspvdb_year")
        if st == "older":
            return "good", f"USPVDB solar farm, operating since {y}"
        if st in ("new", "dont_care"):
            return "warn", f"USPVDB solar farm built {y}, not yet there in {a}"
        return "none", "not in USPVDB"
    if q["truth"] == "hansen":
        y = s.get("hansen_loss_year")
        if y is not None and a < y <= b:
            return "good", f"Hansen forest loss in {y}"
        if y is not None:
            return "warn", f"Hansen forest loss in {y}, outside the window"
        return "none", f"no Hansen loss · tree cover 2000: {s.get('tree_cover_2000', '?')} %"
    ca, cb = nl.get(str(a)), nl.get(str(b))
    text = f"NLCD {NLCD.get(ca, '?')} → {NLCD.get(cb, '?')}"
    if cb in DEVELOPED and ca not in (21, *DEVELOPED):
        return "good", text
    return ("warn" if cb in DEVELOPED else "none"), text


def tally(q: dict) -> dict[str, int]:
    out = {"good": 0, "warn": 0, "none": 0}
    for s in q["sites"]:
        out[verdict(q, s)[0]] += 1
    return out


LEGEND = {
    "solar": ("new solar farm in USPVDB", "solar farm built before the window", "not in USPVDB"),
    "solar-year": ("solar farm operating in 2019", "built after 2019", "not in USPVDB"),
    "hansen": ("Hansen forest loss in the window", "Hansen loss in another year", "no Hansen loss"),
    "nlcd": ("NLCD: became developed", "developed in both years", "not developed in NLCD"),
}


def card(q: dict, s: dict, chips: tuple) -> str:
    (sa, da, ya), (sb, db, yb) = chips
    kind, text = verdict(q, s)
    lat, lon = s["lat"], s["lon"]
    maps = f"https://www.google.com/maps/@{lat:.6f},{lon:.6f},400m/data=!3m1!1e3"
    figs = "".join(
        f'<figure><img src="{src}" alt="NAIP {yr} around the site" width="{PX}" height="{PX}" loading="lazy">'
        f"<figcaption>NAIP {yr} · {html.escape(when)}</figcaption></figure>"
        if src
        else f'<figure><div class="missing">{html.escape(when)}</div><figcaption>NAIP {yr}</figcaption></figure>'
        for src, when, yr in ((sa, da, ya), (sb, db, yb))
    )
    if "change" in s:
        score = f"change {s['change']:+.2f} · score {s['score_from']:.2f} → {s['score_to']:.2f}"
        if s.get("conditions"):
            score += f" · farmland {q['years'][0]}: {s['conditions'][0]:.2f}"
    else:
        score = f"similarity {s['similarity']:.2f}"
    return (
        f'<article class="card"><div class="pair">{figs}</div>'
        f'<p class="verdict {kind}"><span class="dot" aria-hidden="true"></span>{html.escape(text)}</p>'
        f'<p class="meta"><span class="rank">#{s["rank"]}</span> {html.escape(score)} · {s["region"][3:]} · '
        f'<a href="{maps}" target="_blank" rel="noopener">{lat:.4f}, {lon:.4f}</a></p></article>'
    )


def section(q: dict, chips: list) -> str:
    t = tally(q)
    n = sum(t.values())
    leg = LEGEND[q["truth"]]
    bar = "".join(
        f'<span class="seg {k}" style="flex:{v}" title="{html.escape(label)}: {v}"></span>'
        for k, v, label in zip(("good", "warn", "none"), t.values(), leg, strict=True)
        if v
    )
    keys = "".join(
        f'<li><span class="sw {k}" aria-hidden="true"></span>{html.escape(label)} <b>{v}</b></li>'
        for k, v, label in zip(("good", "warn", "none"), t.values(), leg, strict=True)
    )
    st, req = q["stats"], q["request"]
    if q["endpoint"] == "/v1/change":
        lines = f"lines {req['line_from']:.3f} ({q['years'][0]}) / {req['line_to']:.3f} ({q['years'][-1]})"
        if req.get("conditions"):
            lines += f"; condition: farmland ≥ {req['conditions'][0]['min']:.3f} in {q['years'][0]}"
        how = (f"POST /v1/change, {req['layer_from']} → {req['layer_to']}, {req['direction']}; {lines}. "
               f"{st['cells_scanned'] / 1e6:.1f} M cells scanned, {st['candidates']:,} above the line, "
               f"{st['kept']:,} kept. {q['warm_s']:.1f} s.")  # fmt: skip
    else:
        how = (f"POST /v1/search on {req['layer']} (one older year), {req['regions'][0]}; "
               f"{st.get('cells_scanned', 0) / 1e6:.1f} M cells scanned. {q['warm_s']:.1f} s.")  # fmt: skip
    years = " → ".join(str(y) for y in q["years"])
    cards = "".join(card(q, s, c) for s, c in zip(q["sites"], chips, strict=False))
    return f"""<section id="{q["id"]}" aria-labelledby="h-{q["id"]}">
<header class="q"><p class="years">{years}</p><h2 id="h-{q["id"]}">{html.escape(q["question"])}</h2>
<p class="how">{html.escape(how)} Examples: {html.escape(q["examples"])}.</p>
<p class="note">{html.escape(NOTES.get(q["id"], ""))}</p></header>
<div class="tally"><p class="tl">Top {n} sites against the registry</p><div class="bar">{bar}</div><ul>{keys}</ul></div>
<div class="grid">{cards}</div></section>"""


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("demo_json", type=Path)
    p.add_argument("naip_parts", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--top", type=int, default=12)
    args = p.parse_args()
    demo = json.loads(args.demo_json.read_text())
    years = sorted({y for q in demo["queries"] for y in NAIP[q["id"]]} | set(FALLBACK.values()))
    idx = {y: year_index(args.naip_parts, y) for y in years}

    def pair(qid: str, s: dict) -> tuple:
        out = []
        for y in NAIP[qid]:
            src, when = chip(idx[y], s["lon"], s["lat"])
            used = y
            if src is None and y in FALLBACK:
                src2, when2 = chip(idx[FALLBACK[y]], s["lon"], s["lat"])
                if src2:
                    src, when, used = src2, when2, FALLBACK[y]
            out.append((src, when, used))
        return tuple(out)

    sections = []
    with ThreadPoolExecutor(16) as pool:
        for q in demo["queries"]:
            chips = list(pool.map(lambda s, qid=q["id"]: pair(qid, s), q["sites"][: args.top]))
            sections.append(section(q, chips))
    nav = "".join(f'<a href="#{q["id"]}">{html.escape(q["question"])}</a>' for q in demo["queries"])
    args.out.write_text(PAGE.format(run=demo["run_id"], nav=nav, sections="\n".join(sections), top=args.top))
    print(f"{args.out} ({args.out.stat().st_size / 1e6:.1f} MB)")


PAGE = """<title>Earthgrep Multiyear Queries</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;600&family=IBM+Plex+Sans:wght@400;600&family=Source+Serif+4:wght@600&display=swap">
<style>
:root {{
  --bg: #f5f6f2; --panel: #ffffff; --ink: #161a17; --ink2: #545b55; --line: #dde2da; --accent: #1f5f8b;
  --good: #1e7a46; --warn: #b26a00; --none: #8a918b; --hl: #ffd600;
  --display: "Source Serif 4", Georgia, serif; --body: "IBM Plex Sans", "Helvetica Neue", Arial, sans-serif;
  --mono: "IBM Plex Mono", ui-monospace, Menlo, monospace;
}}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{
  --bg: #121513; --panel: #1b1f1c; --ink: #e9ece7; --ink2: #a6ada6; --line: #2c322d; --accent: #7fb6dc;
  --good: #5cc28a; --warn: #e3a64a; --none: #7d847e; color-scheme: dark; }} }}
:root[data-theme="dark"] {{
  --bg: #121513; --panel: #1b1f1c; --ink: #e9ece7; --ink2: #a6ada6; --line: #2c322d; --accent: #7fb6dc;
  --good: #5cc28a; --warn: #e3a64a; --none: #7d847e; color-scheme: dark; }}
body {{ background: var(--bg); color: var(--ink); font: 15px/1.5 var(--body); }}
main {{ max-width: 1240px; margin: 0 auto; padding-block: 32px 48px; display: grid; gap: 44px;
  padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px)); }}
h1 {{ font: 600 32px/1.15 var(--display); margin: 0; text-wrap: balance; }}
.lede {{ color: var(--ink2); max-width: 72ch; margin: 10px 0 0; }}
nav {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 16px; }}
nav a {{ border: 1px solid var(--line); background: var(--panel); border-radius: 999px; padding: 4px 12px;
  color: var(--ink); text-decoration: none; font-size: 13px; }}
nav a:hover {{ border-color: var(--accent); }}
section {{ display: grid; gap: 14px; scroll-margin-top: 16px; }}
.years {{ font: 600 13px var(--mono); color: var(--accent); margin: 0; letter-spacing: .04em; }}
h2 {{ font: 600 23px/1.2 var(--display); margin: 2px 0 0; text-wrap: balance; }}
.how {{ color: var(--ink2); font-size: 13px; max-width: 110ch; margin: 6px 0 0; }}
.note {{ max-width: 80ch; margin: 8px 0 0; }}
.tally {{ background: var(--panel); border: 1px solid var(--line); border-radius: 6px; padding: 12px 14px; }}
.tl {{ margin: 0 0 8px; font-size: 12px; text-transform: uppercase; letter-spacing: .06em; color: var(--ink2); }}
.bar {{ display: flex; gap: 2px; height: 12px; border-radius: 4px; overflow: hidden; }}
.seg.good, .sw.good, .verdict.good .dot {{ background: var(--good); }}
.seg.warn, .sw.warn, .verdict.warn .dot {{ background: var(--warn); }}
.seg.none, .sw.none, .verdict.none .dot {{ background: var(--none); }}
.tally ul {{ list-style: none; display: flex; flex-wrap: wrap; gap: 6px 18px; margin: 8px 0 0; padding: 0;
  font-size: 13px; }}
.tally li {{ display: flex; align-items: center; gap: 6px; }}
.sw {{ width: 10px; height: 10px; border-radius: 2px; display: inline-block; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 380px), 1fr)); gap: 14px; }}
.card {{ background: var(--panel); border: 1px solid var(--line); border-radius: 6px; padding: 10px; min-width: 0;
  display: grid; gap: 6px; }}
.pair {{ display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }}
figure {{ margin: 0; min-width: 0; }}
img, .missing {{ width: 100%; height: auto; aspect-ratio: 1; display: block; border-radius: 3px; }}
.missing {{ background: var(--line); color: var(--ink2); display: grid; place-items: center; font-size: 12px; }}
figcaption {{ font: 12px var(--mono); color: var(--ink2); margin-top: 3px; }}
.verdict {{ margin: 0; font-weight: 600; font-size: 14px; display: flex; gap: 8px; align-items: baseline; }}
.dot {{ width: 9px; height: 9px; border-radius: 50%; flex: none; transform: translateY(-1px); }}
.meta {{ margin: 0; font-size: 12.5px; color: var(--ink2); font-variant-numeric: tabular-nums; }}
.rank {{ font: 600 12.5px var(--mono); color: var(--ink); }}
a {{ color: var(--accent); }}
a:focus-visible {{ outline: 2px solid var(--accent); outline-offset: 2px; }}
footer {{ color: var(--ink2); font-size: 12px; max-width: 100ch; display: grid; gap: 6px; }}
</style>
<main>
<header>
  <h1>Multiyear queries over New England</h1>
  <p class="lede">Five example questions answered by the Earthgrep search service on the AlphaEarth 40 m layers for
  2017 to 2025, without the chat agent: a query vector from example places, an "is it there" line per year, one
  service call. Each site is labelled with a public registry (USPVDB, Hansen forest loss, Annual NLCD) and shown on
  NAIP aerial photos before and after; the yellow square is the site's best 40 m cell, each photo 240 m across.
  The tally covers the top 100 sites; the cards show the top {top}.</p>
  <nav aria-label="Queries">{nav}</nav>
</header>
{sections}
<footer>
  <p>Run {run}. The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind
  (CC-BY 4.0). Imagery: USDA NAIP (public domain) via the Planetary Computer. Truth: USPVDB v4 (USGS, LBNL),
  Hansen/UMD/Google/USGS/NASA Global Forest Change v1.13 (CC BY 4.0), Annual NLCD Collection 1.2 (USGS). Examples:
  © OpenStreetMap contributors (ODbL).</p>
  <p>NAIP in New England ends in 2023, so sites that changed in 2024 or 2025 still look unchanged in the right-hand
  photo. "Not in USPVDB" includes small solar farms the registry misses and real changes that are not solar.</p>
</footer>
</main>
"""


if __name__ == "__main__":
    main()
