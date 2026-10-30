"""Before/after NAIP chips of the cells multiyear_ne.sample_pairs drew, grouped by cosine band, as one HTML page.

    uv run python -m multiyear_ne.gallery results/pairs-2021-2023-<run_id>.json <naip partitions dir> out.html

<naip partitions dir> holds the Planetary Computer `naip` stac-geoparquet partitions (as `build-naip-index` downloads
them; plan §5.1). For each year the footprint index is the newest item per quarter quad of that year's partition
only, so a chip shows that campaign, not the newest photo. Chips are 240 m squares (6 x 6 cells) around the cell
centre in Web Mercator, read with earthgrep_tools.naip (anonymous COG range reads); the 40 m cell is outlined
(axis-aligned in Mercator: within a degree or two of the UTM cell). NAIP is USDA imagery, public domain.
"""

import argparse
import base64
import html
import io
import json
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import pyarrow.parquet as pq
from PIL import Image, ImageDraw
from pyproj import Transformer

from earthgrep_tools import naip

HALF_M = 120.0  # chip half-size on the ground
PX = 240
COLS = ["id", "bbox", "datetime", "proj:epsg", "proj:transform", "assets"]
TO_MERC = Transformer.from_crs(4326, 3857, always_xy=True)
TO_WGS = Transformer.from_crs(3857, 4326, always_xy=True)


def year_index(parts: Path, year: int) -> naip.NaipIndex:
    files = sorted(parts.glob(f"*_{year}-*.parquet"))
    if not files:
        raise FileNotFoundError(f"no NAIP partition for {year} in {parts}")
    tables = [pq.read_table(f, columns=COLS) for f in files]
    return naip.NaipIndex(naip.build_index(tables, date(year, 1, 1)), name=f"naip-{year}")


def chip(idx: naip.NaipIndex, lon: float, lat: float) -> tuple[str | None, str]:
    """(data URI of a JPEG chip with the cell outlined, capture date) or (None, reason)."""
    x, y = TO_MERC.transform(lon, lat)
    h = HALF_M / math.cos(math.radians(lat))  # Mercator metres per ground metre
    merc = (x - h, y - h, x + h, y + h)
    w, s = TO_WGS.transform(merc[0], merc[1])
    e, n = TO_WGS.transform(merc[2], merc[3])
    items = idx.lookup((w, s, e, n))
    if not items:
        return None, "no NAIP item"
    chosen, _ = naip.choose_items(items, (w, s, e, n))
    img, used = naip.mosaic([naip.read_rgba(i, merc, PX) for i in chosen])
    if img is None:
        return None, "empty read"
    im = Image.fromarray(img[..., :3])
    d = ImageDraw.Draw(im)
    c, r = PX / 2, PX * 20 / (2 * HALF_M)  # 40 m cell = 20 m half-size
    d.rectangle((c - r - 1, c - r - 1, c + r + 1, c + r + 1), outline=(0, 0, 0), width=1)
    d.rectangle((c - r, c - r, c + r, c + r), outline=(255, 214, 0), width=2)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=86)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode(), chosen[used[0]].captured.isoformat()


def page(pairs: dict, rows: list[list[dict]]) -> str:
    a, b = pairs["a"], pairs["b"]
    sections = []
    for band, cells in zip(pairs["bands"], rows, strict=True):
        lo, hi = band["lo"], min(band["hi"], 1.0)
        name = band.get("label") or (f"cosine {lo:.3f} to {hi:.3f}" if lo > -1 else f"cosine below {hi:.2f}")
        cards = []
        for c in cells:
            lon, lat = c["lonlat"]
            maps = f"https://www.google.com/maps/@{lat:.6f},{lon:.6f},250m/data=!3m1!1e3"
            figs = "".join(
                f'<figure><img src="{src}" alt="NAIP {yr}" width="{PX}" height="{PX}" loading="lazy">'
                f"<figcaption>{yr} · {html.escape(when)}</figcaption></figure>"
                if src
                else f'<figure><div class="missing">{html.escape(when)}</div><figcaption>{yr}</figcaption></figure>'
                for yr, src, when in (
                    (c.get("year_a", a), c["src_a"], c["date_a"]),
                    (c.get("year_b", b), c["src_b"], c["date_b"]),
                )
            )
            tag = html.escape(c.get("tag") or f"{c['cos']:.3f}")  # a sample may label its cards itself
            cards.append(
                f'<article class="card"><div class="pair">{figs}</div><p class="meta"><span class="cos">{tag}</span> '
                f'{c["state"][3:]} · <a href="{maps}" target="_blank" rel="noopener">{lat:.5f}, {lon:.5f}</a></p>'
                "</article>"
            )
        note = band.get("note") or f"{100 * band['share']:.1f} % of New England cells are in this band"
        sections.append(
            f'<section><h2>{html.escape(name)}</h2><p class="share">{html.escape(note)}</p>'
            f'<div class="grid">{"".join(cards)}</div></section>'
        )
    title = pairs.get("title", "What a cosine of 0.95 vs 0.98 looks like on the ground")
    lede = pairs.get("lede") or LEDE.format(a=a, b=b, n=f"{pairs['cells']:,}")
    return TEMPLATE.format(
        page_title=html.escape(pairs.get("page_title", "Cosine Bands on NAIP")),
        title=html.escape(title),
        lede=html.escape(lede),
        run=pairs["run_id"],
        sections="".join(sections),
    )


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("pairs_json", type=Path)
    p.add_argument("naip_parts", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--fallback-a", type=int, help="NAIP year to use where year a has no photo (Maine skipped 2016)")
    p.add_argument("--fallback-b", type=int, help="the same for year b")
    args = p.parse_args()
    pairs = json.loads(args.pairs_json.read_text())
    cells = [c for band in pairs["bands"] for c in band["cells"]]
    for side, fallback in (("a", args.fallback_a), ("b", args.fallback_b)):
        for year in (pairs[side], fallback):
            todo = [c for c in cells if c.get(f"src_{side}") is None] if year else []
            if not todo:
                continue
            idx = year_index(args.naip_parts, year)
            with ThreadPoolExecutor(16) as pool:
                got = list(pool.map(lambda c, idx=idx: chip(idx, *c["lonlat"]), todo))
            for c, (src, when) in zip(todo, got, strict=True):
                if src or year == pairs[side]:
                    c.update({f"src_{side}": src, f"date_{side}": when, f"year_{side}": year})
    rows, k = [], 0
    for band in pairs["bands"]:
        rows.append(cells[k : k + len(band["cells"])])
        k += len(band["cells"])
    args.out.write_text(page(pairs, rows))
    missing = sum(1 for c in cells for s in (c["src_a"], c["src_b"]) if s is None)
    print(f"{args.out} ({args.out.stat().st_size / 1e6:.1f} MB, {len(cells)} cells, {missing} chips missing)")


LEDE = (
    "Random New England cells from each similarity band between their {a} and {b} AlphaEarth vectors ({n} cells in "
    "all), shown on the NAIP aerial photos of those two years. The yellow square is the 40 m cell; each photo is 240 m "
    "across. Cells are drawn uniformly within a band, so the mix of forest, farm and town is the band's own."
)

TEMPLATE = """<title>{page_title}</title>
<meta name="claude:viewport-fit-sides" content="cover">
<style>
/* Layout: one column of bands, each a responsive grid of before/after cards; the cosine is the label that matters. */
:root {{
  --bg: #f6f7f4; --panel: #ffffff; --ink: #161a17; --ink2: #545b55; --line: #dfe3dc; --accent: #1f5f8b;
  --hl: #ffd600;
  --display: "Source Serif 4", Georgia, serif; --body: "IBM Plex Sans", "Helvetica Neue", Arial, sans-serif;
  --mono: "IBM Plex Mono", ui-monospace, Menlo, monospace;
}}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{
  --bg: #121513; --panel: #1b1f1c; --ink: #e9ece7; --ink2: #a6ada6; --line: #2c322d; --accent: #7fb6dc;
  color-scheme: dark; }} }}
:root[data-theme="dark"] {{
  --bg: #121513; --panel: #1b1f1c; --ink: #e9ece7; --ink2: #a6ada6; --line: #2c322d; --accent: #7fb6dc;
  color-scheme: dark; }}
body {{ background: var(--bg); color: var(--ink); font: 15px/1.5 var(--body); }}
main {{ max-width: 1240px; margin: 0 auto; padding-block: 32px 48px;
  padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px));
  display: grid; gap: 36px; }}
h1 {{ font: 600 30px/1.15 var(--display); margin: 0; text-wrap: balance; }}
.lede {{ color: var(--ink2); max-width: 70ch; margin: 8px 0 0; }}
h2 {{ font: 600 20px/1.2 var(--display); margin: 0; }}
.share {{ color: var(--ink2); margin: 2px 0 14px; font-size: 13px; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 380px), 1fr)); gap: 14px; }}
.card {{ background: var(--panel); border: 1px solid var(--line); border-radius: 6px; padding: 10px; min-width: 0; }}
.pair {{ display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }}
figure {{ margin: 0; min-width: 0; }}
img, .missing {{ width: 100%; height: auto; aspect-ratio: 1; display: block; border-radius: 3px; }}
.missing {{ background: var(--line); color: var(--ink2); display: grid; place-items: center; font-size: 12px; }}
figcaption {{ font: 12px var(--mono); color: var(--ink2); margin-top: 3px; }}
.meta {{ margin: 8px 0 0; font-size: 13px; color: var(--ink2); display: flex; gap: 6px; flex-wrap: wrap;
  align-items: baseline; }}
.cos {{ font: 600 15px var(--mono); color: var(--ink); font-variant-numeric: tabular-nums; }}
a {{ color: var(--accent); }}
a:focus-visible {{ outline: 2px solid var(--accent); outline-offset: 2px; }}
footer {{ color: var(--ink2); font-size: 12px; max-width: 90ch; }}
</style>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;600&family=IBM+Plex+Sans:wght@400;600&family=Source+Serif+4:wght@600&display=swap">
<main>
<header>
  <h1>{title}</h1>
  <p class="lede">{lede}</p>
</header>
{sections}
<footer>Run {run}. Imagery: USDA NAIP (public domain), read from the Planetary Computer's public COGs. The AlphaEarth
Foundations Satellite Embedding dataset is produced by Google and Google DeepMind (CC-BY 4.0).</footer>
</main>
"""


if __name__ == "__main__":
    main()
