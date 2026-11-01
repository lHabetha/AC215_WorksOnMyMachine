"""Photo strips for cells the whole-history store keeps (Linus's part 1): one NAIP photo per campaign, newest left,
and the cell's cosine to 2025 in every year 2017-2024 under it, so the years NAIP did not fly are covered by the data.

    uv run python scripts/history_strips.py [--per-band 8] [--seed 0]     # -> $EG_WORK/history-strips-<run_id>.html

Cells are drawn at random from the store (multiyear_ne.historystore, $EG_HIST, t = 0.05) in bands of their max change
(max over 2017-2024 of 1 - cos(v_Y, v_2025)): 0.05-0.10, 0.10-0.20, 0.20-0.40, above 0.40. New England NAIP
campaigns are 2016, 2018, 2021 and 2023 (Maine from 2018); a missing campaign shows as an empty tile. Years between
campaigns have no aerial photo; Sentinel-2 would fill them and is not used here.
"""

import argparse
import html
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from earthgrep.aef import decode
from earthgrep.runlog import get_logger, run
from earthgrep_search.change import scores_of
from multiyear_ne.gallery import PX, chip, year_index
from multiyear_ne.historystore import HistoryStore, store_dir
from multiyear_ne.layers import NE, WORK, YEARS
from multiyear_ne.sample_pairs import centre_lonlat
from multiyear_ne.tryit import CAMPAIGNS, EYE, NAIP_PARTS

log = get_logger("multiyear-ne")
BANDS = ((0.05, 0.10), (0.10, 0.20), (0.20, 0.40), (0.40, 2.0))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--per-band", type=int, default=8)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--t", type=float, default=0.05)
    args = p.parse_args()
    rng = np.random.default_rng(args.seed)
    st = HistoryStore(store_dir(args.t), processes=4)
    try:
        regs = [r for r in NE if r in st.ids]
        mc = {r: np.load(st.root / f"{r}.maxchange.npy").astype(np.float32) for r in regs}
        all_mc = np.concatenate([mc[r] for r in regs])
        owner = np.concatenate([np.full(len(mc[r]), i) for i, r in enumerate(regs)])
        local = np.concatenate([np.arange(len(mc[r])) for r in regs])
        picks = []
        for lo, hi in BANDS:
            idx = np.flatnonzero((all_mc > lo) & (all_mc <= hi))
            share = len(idx) / len(all_mc)
            picks.append((lo, hi, share, rng.choice(idx, min(args.per_band, len(idx)), replace=False)))
        with run() as run_id:
            sections = []
            idxs = {y: year_index(NAIP_PARTS, y) for y in CAMPAIGNS}
            for lo, hi, share, idx in picks:
                cells = []
                for i in idx.tolist():
                    r, row = regs[owner[i]], int(local[i])
                    cid = int(st.ids[r][row])
                    vy = {
                        y: decode(np.load(st.root / f"{r}.{y}.npy", mmap_mode="r")[row : row + 1])[0]
                        for y in YEARS[:-1]
                    }
                    v25, _ = scores_of(st.key, st.rowidx, EYE, np.array([cid], np.uint64), [r])
                    cos = {y: float(vy[y] @ v25[0]) for y in YEARS[:-1]}
                    lon, lat = centre_lonlat(cid)
                    cells.append(
                        {"region": r, "cell": cid, "lon": lon, "lat": lat, "max": float(all_mc[i]), "cos": cos}
                    )
                with ThreadPoolExecutor(16) as pool:
                    chips = list(
                        pool.map(lambda c: [chip(idxs[y], c["lon"], c["lat"]) for y in CAMPAIGNS[::-1]], cells)
                    )
                sections.append(section(lo, hi, share, cells, chips))
                log.info("strips band", extra={"lo": lo, "hi": hi, "cells": len(cells)})
            path = WORK / f"history-strips-{run_id}.html"
            path.write_text(PAGE.format(run=run_id, sections="\n".join(sections), n=len(all_mc)))
            print(path)
    finally:
        st.close()


def shade(c: float) -> str:
    """Background strength for a cosine: 1.0 -> none, 0.6 or less -> the most (capped so the number stays legible on
    either theme)."""
    a = min(1.0, max(0.0, (1 - c) / 0.4))
    return f"color-mix(in srgb, var(--hot) {round(55 * a)}%, transparent)"


def section(lo: float, hi: float, share: float, cells: list[dict], chips: list) -> str:
    cards = []
    for c, ch in zip(cells, chips, strict=True):
        figs = "".join(
            f'<figure><img src="{src}" alt="NAIP {y}" width="{PX}" height="{PX}" loading="lazy">'
            f"<figcaption>{y} · {html.escape(when)}</figcaption></figure>"
            if src
            else f'<figure><div class="missing">{html.escape(when)}</div><figcaption>{y}</figcaption></figure>'
            for y, (src, when) in zip(CAMPAIGNS[::-1], ch, strict=True)
        )
        years = [2025, *sorted(c["cos"], reverse=True)]
        strip = "".join(
            f'<span class="yr" style="background:{shade(c["cos"].get(y, 1.0))}" title="cos to 2025 in {y}">'
            f"<b>{y}</b>{'—' if y == 2025 else f'{c["cos"][y]:.2f}'}</span>"
            for y in years
        )
        maps = f"https://www.google.com/maps/@{c['lat']:.6f},{c['lon']:.6f},300m/data=!3m1!1e3"
        cards.append(
            f'<article class="card"><div class="strip">{figs}</div><div class="years">{strip}</div>'
            f'<p class="meta">max change {c["max"]:.2f} · {c["region"][3:]} · <a href="{maps}" target="_blank" '
            f'rel="noopener">{c["lat"]:.4f}, {c["lon"]:.4f}</a></p></article>'
        )
    top = "above 0.40" if hi > 1 else f"{lo:.2f} to {hi:.2f}"
    note = f"{share:.0%} of the cells with history are in this band."
    return (f'<section><h2>Max change {top}</h2><p class="note">{note}</p>'
            f'<div class="list">{"".join(cards)}</div></section>')  # fmt: skip


PAGE = """<title>History Photo Strips</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;600&family=IBM+Plex+Sans:wght@400;600&family=Source+Serif+4:wght@600&display=swap">
<style>
:root {{ --bg: #f5f6f2; --panel: #fff; --ink: #161a17; --ink2: #545b55; --line: #dde2da; --accent: #1f5f8b;
  --hot: #c2410c; --display: "Source Serif 4", Georgia, serif; --body: "IBM Plex Sans", Arial, sans-serif;
  --mono: "IBM Plex Mono", Menlo, monospace; }}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{ --bg: #121513; --panel: #1b1f1c;
  --ink: #e9ece7; --ink2: #a6ada6; --line: #2c322d; --accent: #7fb6dc; --hot: #fb923c; color-scheme: dark; }} }}
:root[data-theme="dark"] {{ --bg: #121513; --panel: #1b1f1c; --ink: #e9ece7; --ink2: #a6ada6; --line: #2c322d;
  --accent: #7fb6dc; --hot: #fb923c; color-scheme: dark; }}
body {{ background: var(--bg); color: var(--ink); font: 15px/1.5 var(--body); }}
main {{ max-width: 1200px; margin: 0 auto; padding-block: 32px 48px; display: grid; gap: 36px;
  padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px)); }}
h1 {{ font: 600 30px/1.15 var(--display); margin: 0; text-wrap: balance; }}
.lede {{ color: var(--ink2); max-width: 75ch; margin: 8px 0 0; }}
h2 {{ font: 600 21px/1.2 var(--display); margin: 0; }}
.note {{ color: var(--ink2); font-size: 13px; margin: 2px 0 12px; }}
.list {{ display: grid; gap: 14px; }}
.card {{ background: var(--panel); border: 1px solid var(--line); border-radius: 6px; padding: 10px; display: grid;
  gap: 8px; min-width: 0; }}
.strip {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 6px; }}
figure {{ margin: 0; min-width: 0; }}
img, .missing {{ width: 100%; height: auto; aspect-ratio: 1; display: block; border-radius: 3px; }}
.missing {{ background: var(--line); color: var(--ink2); display: grid; place-items: center; font-size: 12px; }}
figcaption {{ font: 12px var(--mono); color: var(--ink2); margin-top: 3px; }}
.years {{ display: grid; grid-template-columns: repeat(9, minmax(0, 1fr)); gap: 3px; }}
.yr {{ font: 12px var(--mono); border: 1px solid var(--line); border-radius: 4px; padding: 2px 4px; display: grid;
  text-align: center; font-variant-numeric: tabular-nums; }}
.yr b {{ font-weight: 600; font-size: 11px; color: var(--ink2); }}
.meta {{ margin: 0; font-size: 13px; color: var(--ink2); }}
a {{ color: var(--accent); }}
footer {{ color: var(--ink2); font-size: 12px; }}
@media (max-width: 560px) {{ .years {{ grid-template-columns: repeat(5, minmax(0, 1fr)); }} }}
</style>
<main>
<header><h1>Cells the whole-history store keeps</h1>
<p class="lede">New England cells whose AlphaEarth vector moved away from 2025 in some year (max change above 0.05), so
the store keeps all their years ({n:,} cells). Each strip shows the NAIP photo of every New England campaign, newest
left (2023, 2021, 2018, 2016); the yellow square is the 40 m cell, each photo 240 m across. Under it, the cosine to
2025 in every year, 2025 to 2017: the darker, the more different. NAIP does not fly every year, so the numbers cover
the years in between.</p></header>
{sections}
<footer>Run {run}. The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind
(CC-BY 4.0). Photos: USDA NAIP (public domain), via the Planetary Computer.</footer>
</main>
"""


if __name__ == "__main__":
    main()
