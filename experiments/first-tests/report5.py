"""Build out/test5_report.html (self-contained) from out/test5_seed_objects.json."""
import base64, html, json
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import aef

OUT = aef.OUT
d = json.load(open(OUT / "test5_seed_objects.json"))
BLUE, ORANGE, AQUA = "#2a78d6", "#eb6834", "#1baf7a"
seeds, objs, loo, P = d["seeds"], d["objects"], d["loo"], d["params"]
SHOW = P["show"]


def apple(lat, lon): return f"https://maps.apple.com/?ll={lat:.5f},{lon:.5f}&z=15&t=k"
def links(lat, lon):
    return (f'<a href="{aef.gmaps_link(lat, lon)}" target="_blank">Google Maps</a> · '
            f'<a href="{apple(lat, lon)}" target="_blank">Apple Maps</a> · '
            f'<a href="{aef.gearth_link(lat, lon)}" target="_blank">Google Earth</a>')
def chip(lat, lon, title, sub="", half_km=1.5):
    return (f'<figure class="chip"><div class="img"><img loading="lazy" src="{aef.esri_chip_url(lat, lon, half_km)}" alt="">'
            f'<div class="cross"></div></div><figcaption><b>{html.escape(title)}</b><br>{sub}<br>'
            f'<code>{lat:.5f}, {lon:.5f}</code> · chip {2*half_km:.0f} km wide<br>{links(lat, lon)}</figcaption></figure>')
def table(rows, header):
    return ("<table><thead><tr>" + "".join(f"<th>{c}</th>" for c in header) + "</tr></thead><tbody>"
            + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</tbody></table>")
def b64(name): return base64.b64encode((OUT / name).read_bytes()).decode()
def chip_half(ha): return float(np.clip(0.6 * np.sqrt(ha / 100), 1.0, 4.0))

# ---------------- plots ----------------
plt.rcParams.update({"font.family": "sans-serif", "font.size": 11, "axes.edgecolor": "#bbb", "axes.labelcolor": "#333",
                     "xtick.color": "#555", "ytick.color": "#555", "figure.facecolor": "#fcfcfb", "axes.facecolor": "#fcfcfb"})
band = (min(d["seed_to_q"]), max(d["seed_to_q"]))
fig, ax = plt.subplots(figsize=(8, 4.2))
ranks = [o["rank"] for o in objs]
ax.axhspan(band[0], band[1], color="#e8eef8", lw=0, label=f"the 8 seeds' own cosine to the mean vector ({band[0]:.2f}–{band[1]:.2f})")
ax.plot(ranks, [o["max"] for o in objs], color=BLUE, lw=2, label="object max score")
ax.plot(ranks, [o["mean"] for o in objs], color=ORANGE, lw=2, label="object mean score")
ax.axvline(SHOW, color="#999", lw=1, ls="--"); ax.text(SHOW + 1.5, ax.get_ylim()[0] + 0.005, f"top {SHOW}", color="#666")
ax.set_xlabel("rank of object (seed farms excluded, objects ≥ 1 km apart)"); ax.set_ylabel("cosine to mean seed vector")
ax.grid(color="#eee"); ax.spines[["top", "right"]].set_visible(False); ax.legend(frameon=False, fontsize=9, loc="upper right")
ax.set_title("Score by rank for the top 200 objects", loc="left", fontsize=11)
fig.tight_layout(); fig.savefig(OUT / "test5_curve.png", dpi=150); plt.close(fig)

fig, ax = plt.subplots(figsize=(8, 4.2))
centers = (np.array(d["hist_bins"][:-1]) + np.array(d["hist_bins"][1:])) / 2
ax.plot(centers, np.array(d["hist"]) + 1, color=BLUE, lw=2)
for n, v in d["frac_above"].items():
    ax.axvline(v["score"], color="#999", lw=1, ls="--")
    ax.text(v["score"], ax.get_ylim()[1] * 0.5 / (1 + 4 * (n == "30")) if False else 10 ** (5.5 - 1.2 * ["10", "30", "100"].index(n)),
            f"  #{n}: {v['score']:.3f}\n  {v['frac_cells']*100:.4f}% of cells above", fontsize=8, color="#444")
ax.set_yscale("log"); ax.set_xlim(-0.2, 1.0)
ax.set_xlabel("cosine of a cell to the mean seed vector"); ax.set_ylabel("number of 80 m cells (log)")
ax.grid(color="#eee"); ax.spines[["top", "right"]].set_visible(False)
ax.set_title(f"Score distribution over all {d['n_cells']/1e6:.1f} million land cells (seed farms excluded)", loc="left", fontsize=11)
fig.tight_layout(); fig.savefig(OUT / "test5_hist.png", dpi=150); plt.close(fig)

fig, ax = plt.subplots(figsize=(8, 3.6))
names = [f"{i+1}. {l['name'][:30]}" for i, l in enumerate(loo)]
rk = [l["places_above"] + 1 for l in loo]
ax.barh(names, rk, color=AQUA, height=0.55)
for i, (l, r) in enumerate(zip(loo, rk)):
    ax.text(r * 1.15, i, f"rank {r}{'+' if l['capped'] else ''}  (own-farm score {l['ref']:.3f})", va="center", fontsize=8, color="#444")
ax.set_xscale("log"); ax.set_xlim(0.8, max(rk) * 40); ax.invert_yaxis()
ax.set_xlabel("rank of the held-out seed's own farm when searching with the other 7 seeds (log)")
ax.grid(color="#eee", axis="x"); ax.spines[["top", "right"]].set_visible(False)
ax.set_title("Leave-one-out: is a known farm found by the other seven?", loc="left", fontsize=11)
fig.tight_layout(); fig.savefig(OUT / "test5_loo.png", dpi=150); plt.close(fig)

# ---------------- html ----------------
km2 = d["n_cells"] * 0.0064
H = [f"""<!doctype html><html><head><meta charset="utf-8"><title>Test 5: object-level 8-seed solar search</title>
<style>
body{{font:15px/1.45 -apple-system,Helvetica,Arial,sans-serif;max-width:1240px;margin:24px auto;padding:0 16px;color:#222;background:#fff}}
h2{{margin-top:44px;border-top:2px solid #ddd;padding-top:16px}} h3{{margin-top:28px}}
table{{border-collapse:collapse;margin:12px 0;font-size:13.5px}} th,td{{border:1px solid #ccc;padding:4px 7px;text-align:left;vertical-align:top}}
th{{background:#f3f3f3}} code{{background:#f4f4f4;padding:1px 4px}}
.chips{{display:flex;flex-wrap:wrap;gap:14px}} .chip{{margin:0;width:290px;font-size:12.5px}}
.img{{position:relative;width:290px;height:290px;background:#eee}} .img img{{width:290px;height:290px;display:block}}
.cross{{position:absolute;left:50%;top:50%;width:20px;height:20px;margin:-10px 0 0 -10px;border:2px solid #ff0;border-radius:50%;box-shadow:0 0 0 1px #000}}
.note{{background:#fff8dc;border-left:4px solid #e0b000;padding:8px 12px;margin:12px 0}}
img.plot{{max-width:100%;border:1px solid #eee}}
</style></head><body>
<h1>Test 5: find solar farms from 8 seeds, rank whole objects, seed farms excluded, top {SHOW}</h1>

<h2>The experiment</h2>
<p><b>Data.</b> Google's AlphaEarth Satellite Embedding V1, year {d['year']}. Natively every 10 m × 10 m patch of land has a 64-number unit vector
describing what it looked like over the whole year (optical, radar, elevation, climate, seasonality, with surroundings). Each file ships overviews in which
one cell is the re-normalised mean of the 10 m vectors beneath it (Google's documented procedure); we read the 1/8 overview, so
<b>every cell here is {d['cell_m']} m × {d['cell_m']} m = 0.64 ha</b>. The score between a cell and a query vector is their cosine: 1.0 identical, 0 unrelated.</p>
<p><b>Region: not the whole US.</b> Every 2024 tile intersecting longitude {d['bbox'][0]} to {d['bbox'][2]}, latitude {d['bbox'][1]} to {d['bbox'][3]}
(southern California, southern Nevada, most of Arizona, some ocean and Mexico): <b>{d['n_tiles']} tiles, {d['n_cells']:,} land cells outside the seed farms
≈ {km2:,.0f} km²</b>, read in {d['elapsed_s']/60:.0f} minutes over HTTPS on a laptop. Same box and cells as test 4, so the two are directly comparable.</p>
<p><b>Seeds.</b> The same 8 utility-scale solar farms as test 4, one 80 m cell each, each checked on imagery to be on panels. The query vector is the
normalised mean of the 8 seed vectors. (Averaging the seeds and then taking one dot product per cell is the same ranking as taking 8 dot products and
averaging them, so only the cheaper form is computed now.)</p>
<p><b>What an "object" is.</b> A group of touching cells whose scores are within {P['obj_level_drop']} of the best cell in the group. Because panel blocks are
separated by roads and gaps, cells are first allowed to bridge gaps of up to {P['close_m']} m before the connected group is taken; the object's area counts only
the high-scoring cells themselves. This is the design's "objects" step in its simplest form.</p>
<p><b>Seed farms are excluded as objects.</b> For each seed, the object is grown from the seed cell over cells scoring ≥ {P['seed_level']} against that
seed's own vector (test 1 showed everything above 0.85 in the Topaz tile was the farm), padded by {P['pad_m']/1000:.0f} km, and removed from the search.
The seed objects' areas are listed below against the farms' known sizes as a sanity check.</p>
<p><b>Ranking without a threshold.</b> The best remaining cell is taken, its object is grown, recorded and removed (with a {P['pad_m']/1000:.0f} km pad), and this
repeats: up to {P['top_per_tile']} objects per tile, merged across tiles, top {SHOW} shown, top {P['keep']} plotted.</p>
<p><b>Leave-one-out recall.</b> For each seed, a query is built from the other 7 seeds, the held-out seed's own farm gets its score under that query, and we count
how many cells and how many distinct places (≥ 1 km apart) in the whole box score higher. Rank = distinct places above + 1. This measures recall on
8 known farms without any external label source.</p>
<p class="note"><b>Imagery caveat for checking.</b> The chips are current Esri imagery; the embeddings are from {d['year']}. A farm built after {d['year']}
shows panels in the chip but scores low here, and a farm that changed since {d['year']} does the opposite. A mismatch of that kind is not a model error.</p>
<p><small>{aef.ATTRIBUTION}</small></p>

<h2>The 8 seeds</h2>
<div class="chips">{''.join(chip(s['lat'], s['lon'], f"seed {i+1}: {s['name']}", f"object {s['object_ha']:.0f} ha (known ≈ {s['known_ha']} ha)") for i, s in enumerate(seeds))}</div>
<h3>Seed objects as found by the exclusion rule, and how the seeds score against the mean vector</h3>
{table([[f"{i+1}. {s['name'][:36]}", f"{s['object_ha']:,.0f}", f"{s['known_ha']:,}", f"{s['cos_to_q']:.3f}", f"{s['q_max']:.3f}", f"{s['q_mean']:.3f}",
         f"{s['centroid'][0]:.4f}, {s['centroid'][1]:.4f} " + links(*s['centroid'])] for i, s in enumerate(seeds)],
       ["seed", "object area ha", "known size ha", "cos(seed cell, mean vector)", "object max score", "object mean score", "object centroid"])}
<h3>Seed × seed cosine matrix</h3>
{table([[f"{i+1}. {s['name'][:34]}"] + [f"{x:.2f}" for x in row] for i, (s, row) in enumerate(zip(seeds, d['seed_matrix']))],
       ["seed"] + [str(i+1) for i in range(len(seeds))])}

<h2>Plots</h2>
<img class="plot" src="data:image/png;base64,{b64('test5_curve.png')}"><br><br>
<img class="plot" src="data:image/png;base64,{b64('test5_hist.png')}"><br><br>
<img class="plot" src="data:image/png;base64,{b64('test5_loo.png')}">
<p>Fraction of all {d['n_cells']:,} cells scoring above: """ + ", ".join(f"object #{n}: {v['frac_cells']*100:.4f}% ({v['frac_cells']*d['n_cells']:,.0f} cells)" for n, v in d['frac_above'].items()) + """</p>

<h2>Leave-one-out recall</h2>
""" + table([[f"{i+1}. {l['name'][:40]}", f"{l['ref']:.3f}", f"{l['cells_above']:,}", f"{l['ha_above']:,.0f}",
              f"{l['places_above']:,}{'+' if l['capped'] else ''}", f"{l['places_above']+1:,}{'+' if l['capped'] else ''}"] for i, l in enumerate(loo)],
             ["held-out seed", "own farm's score under the other-7 query", "cells above", "ha above", "distinct places above", "rank of own farm"]) + f"""

<h2>Top {SHOW} objects</h2>
{table([[o['rank'], f"{o['max']:.3f}", f"{o['mean']:.3f}", f"{o['ha']:,.0f}", f"{o['lat']:.4f}, {o['lon']:.4f}", o['zone'],
         f"{o['nearest_seed_km']:.1f} km, {html.escape(o['nearest_seed'][:28])}", " ".join(f"{x:.2f}" for x in o['per_seed']), links(o['lat'], o['lon'])]
        for o in objs[:SHOW]],
       ["rank", "max", "mean", "area ha", "centroid lat, lon", "zone", "nearest seed", "cosine to seeds 1..8 (at max cell)", "open"])}
<div class="chips">{''.join(chip(o['lat'], o['lon'], f"#{o['rank']}  max {o['max']:.3f}  mean {o['mean']:.3f}",
                                 f"{o['ha']:,.0f} ha · nearest seed {o['nearest_seed_km']:.0f} km", chip_half(o['ha'])) for o in objs[:SHOW])}</div>
"""]
READING = (OUT / "test5_reading.html").read_text() if (OUT / "test5_reading.html").exists() else "<p>(reading not written yet)</p>"
H.append(f"<h2>Reading the results (written after checking every chip by eye)</h2>{READING}</body></html>")
(OUT / "test5_report.html").write_text("\n".join(H))
print("wrote", OUT / "test5_report.html")
