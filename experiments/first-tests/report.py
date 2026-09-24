"""Build out/report.html: a human-checkable review of the test outputs.

Every location gets its coordinates, an Esri satellite chip (3 km wide, crosshair
at the centre) and links to Google Maps (satellite) and Google Earth, so each
claim can be verified against independent imagery. Reads the JSON files the
tests write; rerun after any test.   Usage: uv run report.py
"""
import html
import json
from pathlib import Path
import aef

OUT = aef.OUT
OUT.mkdir(exist_ok=True)


def chip(lat, lon, title, sub=""):
    return f"""<figure class="chip"><div class="img"><img loading="lazy" src="{aef.esri_chip_url(lat, lon)}" alt="">
      <div class="cross"></div></div>
      <figcaption><b>{html.escape(title)}</b><br>{sub}<br>
      <code>{lat:.5f}, {lon:.5f}</code><br>
      <a href="{aef.gmaps_link(lat, lon)}" target="_blank">Google Maps</a> ·
      <a href="{aef.gearth_link(lat, lon)}" target="_blank">Google Earth</a></figcaption></figure>"""


def table(rows, header):
    h = "".join(f"<th>{c}</th>" for c in header)
    b = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><thead><tr>{h}</tr></thead><tbody>{b}</tbody></table>"


def loc(lat, lon):
    return f'<code>{lat:.4f}, {lon:.4f}</code> <a href="{aef.gmaps_link(lat, lon)}" target="_blank">maps</a>'


parts = [f"""<!doctype html><html><head><meta charset="utf-8"><title>Earthgrep first tests: review</title>
<style>
body{{font:15px/1.45 -apple-system,Helvetica,Arial,sans-serif;max-width:1200px;margin:24px auto;padding:0 16px;color:#222}}
h1,h2,h3{{line-height:1.2}} h2{{margin-top:44px;border-top:2px solid #ddd;padding-top:16px}}
table{{border-collapse:collapse;margin:12px 0;font-size:14px}} th,td{{border:1px solid #ccc;padding:4px 8px;text-align:left;vertical-align:top}}
th{{background:#f3f3f3}} code{{background:#f4f4f4;padding:1px 4px}}
.chips{{display:flex;flex-wrap:wrap;gap:14px}} .chip{{margin:0;width:300px;font-size:13px}}
.img{{position:relative;width:300px;height:300px;background:#eee}} .img img{{width:300px;height:300px;display:block}}
.cross{{position:absolute;left:50%;top:50%;width:22px;height:22px;margin:-11px 0 0 -11px;border:2px solid #ff0;border-radius:50%;box-shadow:0 0 0 1px #000}}
.note{{background:#fff8dc;border-left:4px solid #e0b000;padding:8px 12px;margin:12px 0}}
.pass{{color:#0a7a0a;font-weight:bold}} .warn{{color:#b35900;font-weight:bold}} .fail{{color:#b00020;font-weight:bold}}
</style></head><body>
<h1>Earthgrep first feasibility tests: what was done, exact results, how to double-check</h1>
<p>Data: AlphaEarth Satellite Embedding V1, year 2024, read from the Source Cooperative mirror.
Every chip below is 3 km wide, current Esri World Imagery, with a yellow ring at the exact coordinate; the links open
the same coordinate in Google Maps (satellite) and Google Earth. Interactive maps with the similarity heatmap:
<a href="test1_topaz_2024_t0.85.html">test 1 map</a>, <a href="test2_far_transfer_2024_t0.85.html">test 2 map</a>
(toggle layers top-right; click anywhere to read lat/lon; click a circle for coordinates and a Google Maps link).</p>
<p class="note">How to read "similarity": every 80 m cell has a 64-number unit vector. The cosine similarity between two cells
is their dot product: 1.0 = identical, 0 = unrelated. In this dataset most land pairs sit around 0.3–0.7; above ~0.85 two cells are
"the same kind of place".</p>
<p><small>{aef.ATTRIBUTION}</small></p>
"""]

# ------------------------------------------------------------------ test 1
t1 = OUT / "test1_topaz_2024_t0.85.json"
if t1.exists():
    d = json.load(open(t1))
    q = d["query"]
    parts.append(f"""<h2>Test 1: click one solar farm, find similar cells in the same 82 km tile</h2>
<h3>What the script did</h3>
<ol>
<li>Looked up which 2024 tile covers the query point Topaz Solar Farm ({q['lat']}, {q['lon']}) in the tile index: <code>{html.escape(d['tile'].rsplit('/',1)[1])}</code> (UTM zone 10N).</li>
<li>Read the tile's built-in 1/8 overview: a 1024 × 1024 grid of 80 m cells (each cell is the re-normalised mean of the 64 underlying 10 m vectors, as documented in the dataset README). Read time {d['read_s']:.1f} s; {d['masked_frac']*100:.0f} % of the cells are masked (ocean and the zone boundary at 120° W).</li>
<li>Took the vector of the cell that contains the query point and computed its dot product with every other cell (about 1 million dot products).</li>
<li>Instead of ranking pixels (the top 200 would all be inside Topaz), kept cells above a threshold, grouped touching cells into connected components, and ranked the components by their best cell.</li>
</ol>
<h3>Exact results</h3>
<p>Number of components and cells above each threshold (each cell is 0.64 ha):</p>
{table([[k, v['components'], v['cells'], f"{v['cells']*0.64:,.0f}"] for k, v in d['sweep'].items()],
       ["threshold", "components", "cells", "hectares"])}
<p>Components at threshold {d['thresh']}, all of them (there are only {len(d['components'])}):</p>
{table([[i+1, f"{c['maxsim']:.3f}", f"{c['meansim']:.3f}", c['cells'], f"{c['ha']:.0f}", loc(c['lat'], c['lon'])]
        for i, c in enumerate(d['components'])],
       ["rank", "max sim", "mean sim", "cells", "ha", "component centre (lat, lon)"])}
<p><span class="pass">Reading:</span> every component is a block of Topaz Solar Farm or of California Valley Solar Ranch
(the farm just east of Topaz). Nothing else in the tile scores above 0.80; only below 0.75 do other land types appear.
<span class="warn">Caveat:</span> this tile is mostly ocean and zone mask, so it contains little other land to confuse the query with.
The tile east of 120° W (zone 11N, Kern County) is the real test of false positives.</p>
<h3>Check the component centres yourself</h3>
<div class="chips">{''.join(chip(c['lat'], c['lon'], f"component #{i+1}", f"max sim {c['maxsim']:.3f}, {c['ha']:.0f} ha") for i, c in enumerate(d['components'][:12]))}</div>
""")

# ------------------------------------------------------------------ test 2
t2 = OUT / "test2_far_transfer_2024_t0.85.json"
if t2.exists():
    d = json.load(open(t2))
    q = d["query"]
    parts.append(f"""<h2>Test 2: does the same click work 200–700 km away, in other tiles and UTM zones?</h2>
<h3>What the script did</h3>
<ol>
<li>Took the same Topaz query vector (from the same 80 m layer as test 1).</li>
<li>Listed six large solar farms in other tiles: Kern County CA, Riverside County CA, Boulder City NV, and two in Arizona.
<span class="warn">Their coordinates are from memory and unverified;</span> the chips below show what is actually at each coordinate.</li>
<li>For each tile containing a target, read its 80 m layer (5–7 s each) and scored every cell against the Topaz vector ("single click").</li>
<li>Reported, per target: the best similarity within {d['radius_km']} km of the coordinate, and where the component containing that
cell ranks among all components above {d['thresh']} in that tile. Also the number of components at 0.9 / 0.85 / 0.8 per tile, which is
"how many other places in the tile look at least this similar".</li>
<li>Second pass, "prototype": the best cell near each target becomes a seed. Each target is then re-scored with the normalised mean of
Topaz plus the five <em>other</em> seeds (leave-one-out, so a target never helps find itself). This mimics a user clicking a handful of
examples across the country.</li>
</ol>
<h3>Exact results</h3>
{table([[html.escape(t['name']), loc(t['lat'], t['lon']),
         f"{t['best_sim']:.3f}", f"{t['rank'] or '–'} / {t['n_components']}",
         f"{t['counts']['0.9']} / {t['counts']['0.85']} / {t['counts']['0.8']}",
         f"{t['proto_best_sim']:.3f}", f"{t['proto_rank'] or '–'} / {t['proto_n_components']}",
         f"{t['proto_counts']['0.9']} / {t['proto_counts']['0.85']} / {t['proto_counts']['0.8']}"] for t in d['targets']],
       ["target (as I placed it)", "coordinate", "single click: best sim near target", "rank / components ≥ 0.85",
        "tile components ≥ 0.9 / 0.85 / 0.8", "prototype: best sim near target", "rank / components ≥ 0.85", "tile components ≥ 0.9 / 0.85 / 0.8"])}
<p><span class="fail">Single click does not transfer:</span> only Copper Mountain NV reaches 0.85 (barely) from the Topaz vector alone;
the others sit at 0.73–0.82, and whole tiles have 0–23 components at 0.85. <span class="pass">A handful of seeds mostly fixes recall:</span>
with six seeds, four of six targets are in the top 3 of their tile at 0.89–0.95, <span class="warn">but the candidate count per tile rises to
49–313</span>, so a positives-only prototype will have many false positives; that is why the plan uses a trained probe with negatives.</p>
<h3>Where the best cell near each target actually is (single click → prototype)</h3>
<p>Left chip: the coordinate I typed. Middle: the best-scoring cell near it with the single-click query. Right: the best cell with the
prototype query. If the middle/right chips show panels and the left does not, my coordinate was off but the method found the farm.</p>
""")
    for t in d["targets"]:
        parts.append(f"<h4>{html.escape(t['name'])}</h4><div class='chips'>"
                     + chip(t["lat"], t["lon"], "typed coordinate")
                     + chip(t["best_lat"], t["best_lon"], "single-click best cell", f"sim {t['best_sim']:.3f}")
                     + chip(t["proto_best_lat"], t["proto_best_lon"], "prototype best cell", f"sim {t['proto_best_sim']:.3f}")
                     + "</div>")
    parts.append("<h3>What else the prototype finds: top 5 components per held-out tile (the false-positive candidates)</h3>")
    for t in d["targets"]:
        top = t.get("proto_top", [])[:5]
        parts.append(f"<h4>tile of {html.escape(t['name'])}: {t['proto_n_components']} components ≥ {d['thresh']}</h4><div class='chips'>"
                     + "".join(chip(c["lat"], c["lon"], f"#{i+1}", f"sim {c['maxsim']:.3f}, {c['ha']:.0f} ha") for i, c in enumerate(top))
                     + "</div>")

# ------------------------------------------------------------------ test 3
t3 = OUT / "test3_timeseries.json"
if t3.exists():
    d = json.load(open(t3))
    parts.append(f"""<h2>Test 3: how much does a place's vector move from year to year?</h2>
<h3>What the script did</h3>
<ol>
<li>For four points, for every year 2017–2025, range-read a {d['window_m']} m × {d['window_m']} m window at native 10 m resolution
(that is {d['window_m']//10}×{d['window_m']//10} = {(d['window_m']//10)**2} vectors), averaged them into one unit vector per point-year.</li>
<li>Printed the cosine between consecutive years (1.0 = no change), the cosine to 2017, and the similarity to the 2024 Topaz query.</li>
<li>Also timed each read: this is where we learned that a small 10 m window costs ~15 s, because the files use 1024 × 1024 px blocks
with one block per band.</li>
</ol>
<h3>Exact results</h3>""")
    for pt in d["points"]:
        rows = [r for r in d["records"] if r["name"] == pt["name"]]
        parts.append(f"<h4>{html.escape(pt['name'])} — {loc(pt['lat'], pt['lon'])}</h4>"
                     + table([[r["year"], "–" if r["cos_prev"] is None else f"{r['cos_prev']:.3f}", f"{r['cos_2017']:.3f}",
                               f"{r['sim_topaz24']:.3f}", r["pixels"], f"{r['read_s']:.1f}"] for r in rows],
                             ["year", "cos to previous year", "cos to 2017", "sim to Topaz 2024", "pixels", "read s"]))
    parts.append("<div class='chips'>" + "".join(chip(p["lat"], p["lon"], p["name"]) for p in d["points"]) + "</div>")
    parts.append("""<p><span class="warn">Reading:</span> stable places still drift by 0.02–0.18 per year (grassland and cropland the most),
so raw year-to-year vector distance alone would flag weather and crop rotation as "change". The "Edwards & Sanborn" point has similarity
≈ 0.5–0.6 to Topaz in every year, i.e. it is not on a solar farm; that coordinate was wrong and the construction test still has to be done
with a verified location (EIA-860 gives exact coordinates and operating years).</p>""")
else:
    parts.append("<h2>Test 3</h2><p>test3_timeseries.json not found yet: run <code>uv run test3_timeseries.py</code> (about 10 minutes).</p>")

parts.append("</body></html>")
(OUT / "report.html").write_text("\n".join(parts))
print("wrote", OUT / "report.html")
