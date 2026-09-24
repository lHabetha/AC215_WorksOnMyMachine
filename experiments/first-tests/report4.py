"""Build out/test4_report.html from out/test4_seed_search.json: the write-up for test 4
with seed chips, top-20 chips per method, coordinates, Google/Apple Maps links and plots."""
import html, json
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import aef

OUT = aef.OUT
d = json.load(open(OUT / "test4_seed_search.json"))
COL = {"avg_seed": "#2a78d6", "avg_sims": "#eb6834", "max_sim": "#1baf7a"}
LABEL = {"avg_seed": "A  avg-seed (cosine to mean seed vector)",
         "avg_sims": "B  avg-sims (mean of 8 per-seed cosines)",
         "max_sim": "C  max-sim (best of 8 per-seed cosines)"}


def apple(lat, lon): return f"https://maps.apple.com/?ll={lat:.5f},{lon:.5f}&z=15&t=k"
def links(lat, lon):
    return (f'<a href="{aef.gmaps_link(lat, lon)}" target="_blank">Google Maps</a> · '
            f'<a href="{apple(lat, lon)}" target="_blank">Apple Maps</a> · '
            f'<a href="{aef.gearth_link(lat, lon)}" target="_blank">Google Earth</a>')
def chip(lat, lon, title, sub="", half_km=1.5):
    return (f'<figure class="chip"><div class="img"><img loading="lazy" src="{aef.esri_chip_url(lat, lon, half_km)}" alt="">'
            f'<div class="cross"></div></div><figcaption><b>{html.escape(title)}</b><br>{sub}<br>'
            f'<code>{lat:.5f}, {lon:.5f}</code><br>{links(lat, lon)}</figcaption></figure>')
def table(rows, header):
    return ("<table><thead><tr>" + "".join(f"<th>{c}</th>" for c in header) + "</tr></thead><tbody>"
            + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</tbody></table>")

# ---------------- plots ----------------
plt.rcParams.update({"font.family": "sans-serif", "font.size": 11, "axes.edgecolor": "#bbb", "axes.labelcolor": "#333",
                     "xtick.color": "#555", "ytick.color": "#555", "figure.facecolor": "#fcfcfb", "axes.facecolor": "#fcfcfb"})
fig, ax = plt.subplots(figsize=(8, 4.2))
for m in ["avg_seed", "max_sim", "avg_sims"]:
    sc = [h["score"] for h in d["results"][m]]
    ax.plot(range(1, len(sc) + 1), sc, color=COL[m], lw=2, label=LABEL[m])
ax.axvline(20, color="#999", lw=1, ls="--"); ax.text(21, ax.get_ylim()[0] + 0.01, "top 20", color="#666")
ax.set_xlabel("rank of distinct hit (≥ 1 km apart, ≥ 1 km from seeds)"); ax.set_ylabel("score")
ax.grid(color="#eee"); ax.spines[["top", "right"]].set_visible(False); ax.legend(frameon=False, fontsize=9)
ax.set_title("Score by rank: how fast does similarity fall off after the best hits?", loc="left", fontsize=11)
fig.tight_layout(); fig.savefig(OUT / "test4_curve.png", dpi=150); plt.close(fig)

fig, ax = plt.subplots(figsize=(8, 4.2))
centers = (np.array(d["hist_bins"][:-1]) + np.array(d["hist_bins"][1:])) / 2
for m in ["avg_seed", "max_sim"]:
    ax.plot(centers, np.array(d["hist"][m]) + 1, color=COL[m], lw=2, label=LABEL[m])
ax.set_yscale("log"); ax.set_xlim(-0.2, 1.0)
ax.set_xlabel("score of a cell"); ax.set_ylabel("number of 80 m cells (log)")
ax.grid(color="#eee"); ax.spines[["top", "right"]].set_visible(False); ax.legend(frameon=False, fontsize=9)
ax.set_title(f"Distribution of scores over all {d['n_cells']/1e6:.1f} million land cells in the search box", loc="left", fontsize=11)
fig.tight_layout(); fig.savefig(OUT / "test4_hist.png", dpi=150); plt.close(fig)

# ---------------- html ----------------
import base64
def b64(name): return base64.b64encode((OUT / name).read_bytes()).decode()
seeds = d["seeds"]
km2 = d["n_cells"] * 0.0064
P = [f"""<!doctype html><html><head><meta charset="utf-8"><title>Test 4: 8-seed solar search</title>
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
<h1>Test 4: find solar farms from 8 seeds, no threshold, top 20 distinct hits</h1>

<h2>The experiment</h2>
<p><b>Data.</b> Google's AlphaEarth Satellite Embedding V1, year {d['year']}. The native product describes every 10 m × 10 m patch of land by a
64-number unit vector. We do not read the 10 m data here: each file ships built-in overviews in which one cell is the re-normalised mean of the
vectors beneath it (documented by Google), and we read the 1/8 overview, so <b>every cell in this test is 80 m × 80 m (0.64 ha)</b>. A cell's vector
summarises what that 80 m patch and its surroundings looked like over the whole year 2024 (optical, radar, elevation, climate, seasonality).
The score between two cells is the cosine similarity of their vectors: 1.0 identical, 0 unrelated.</p>
<p><b>Region: not the whole US.</b> The search covers every 2024 tile that intersects the box longitude {d['bbox'][0]} to {d['bbox'][2]},
latitude {d['bbox'][1]} to {d['bbox'][3]} (southern California, southern Nevada, most of Arizona, some ocean and Mexico):
<b>{d['n_tiles']} tiles, {d['n_cells']:,} unmasked 80 m cells ≈ {km2:,.0f} km²</b>. Reading them took {d['elapsed_s']/60:.0f} minutes over HTTPS on a laptop.
The contiguous US would be about 10× more; nothing in the method changes, only time.</p>
<p><b>Seeds.</b> Eight utility-scale solar farms. For each, one 80 m cell was chosen and its satellite chip checked by eye to make sure the cell is on panels
(chips below). The seed vector is that single cell's 64-vector; no neighbourhood averaging.</p>
<p><b>Three scorings of every cell.</b> A: cosine to the normalised mean of the 8 seed vectors. B: the mean of the cell's 8 per-seed cosines.
C (extra, not requested): the maximum of the 8 per-seed cosines, i.e. "how close is this cell to its nearest seed".
<span class="note" style="display:block">A and B must give the same ranking: the mean of dot products equals the dot product with the (unnormalised) mean vector,
and normalising only rescales all scores by one constant. The run confirms it: same top-{len(d['results']['avg_seed'])} locations in the same order =
<b>{d['avg_seed_equals_avg_sims']}</b>. So B is reported for completeness, and C is the genuinely different alternative.</span></p>
<p><b>Rules for a hit.</b> No threshold. Every cell within {d['exclusion_m']/1000:.0f} km of any seed is excluded. Then, per method, the best remaining
cell is taken, every cell within {d['nms_m']/1000:.0f} km of it is dropped, and this repeats (greedy non-maximum suppression), so the 20 hits are 20
distinct places at least 1 km apart. Hits can still be on the same farm as a seed if that farm is bigger than 1 km; the "nearest seed" column
makes those visible rather than hiding them. "blob" is the area of the connected group of cells around the hit scoring within 0.05 of it,
a rough size of the object found.</p>
<p><small>{aef.ATTRIBUTION}</small></p>

<h2>The 8 seeds (chips are 3 km wide, ring = the 80 m seed cell)</h2>
<div class="chips">{''.join(chip(s['lat'], s['lon'], f"seed {i+1}: {s['name']}") for i, s in enumerate(seeds))}</div>
<h3>How similar are the seeds to each other?</h3>
{table([[f"{i+1}. {s['name'][:34]}"] + [f"{x:.2f}" for x in row] + [f"{d['seed_to_avg'][i]:.3f}"]
        for i, (s, row) in enumerate(zip(seeds, d['seed_matrix']))],
       ["seed"] + [str(i+1) for i in range(len(seeds))] + ["cos to mean vector"])}
<p>This matters for reading the results: if two confirmed solar farms only score, say, 0.75 against each other, then a hit at 0.80 is as
"solar-like" as the seeds themselves are to each other.</p>

<h2>Plots</h2>
<img class="plot" src="data:image/png;base64,{b64('test4_curve.png')}"><br><br>
<img class="plot" src="data:image/png;base64,{b64('test4_hist.png')}">
"""]

for m in ["avg_seed", "avg_sims", "max_sim"]:
    res = d["results"][m][:20]
    P.append(f"<h2>{html.escape(LABEL[m])}: top 20</h2>")
    if m == "avg_sims":
        P.append("<p>Identical locations and order to A (see above); scores differ by a constant factor only.</p>")
    P.append(table([[i+1, f"{h['score']:.3f}", f"{h['lat']:.4f}, {h['lon']:.4f}", h["zone"], f"{h['blob_ha']:.0f}",
                     f"{h['nearest_seed_km']:.1f} km, {html.escape(h['nearest_seed'][:30])}",
                     " ".join(f"{x:.2f}" for x in h["per_seed"]), links(h["lat"], h["lon"])] for i, h in enumerate(res)],
                   ["rank", "score", "lat, lon", "zone", "blob ha", "nearest seed", "cosine to seeds 1..8", "open"]))
    if m != "avg_sims":
        P.append('<div class="chips">' + "".join(chip(h["lat"], h["lon"], f"#{i+1}  score {h['score']:.3f}",
                 f"blob {h['blob_ha']:.0f} ha · nearest seed {h['nearest_seed_km']:.1f} km") for i, h in enumerate(res)) + "</div>")

P.append("""<h2>Reading the results (written after checking every chip by eye, 24 Sep 2026)</h2>
<p class="note"><b>Two things to keep in mind before the numbers.</b> First, the seed set is shifted towards desert solar farms: 6 of the 8 seeds are in the
Mojave and Sonoran deserts and only 2 in coastal California, so the averaged vector describes a desert farm more than a solar farm in general.
Second, the "at least 1 km from a seed" rule did not separate hits from the seed farms themselves, because those farms are several km across:
of the 20 hits from method A, <b>only 13 are truly new places</b> (12 unseeded solar farms and 1 false positive); the other 7 are outer parts of
the seeds' own complexes. Both are fine for a first test, and both are easy to fix (seed from OSM across regions; exclude the whole seed object).</p>
<p><b>A (avg-seed) and B (avg-sims) are the same ranking</b>, as predicted; scores differ by a constant factor (B = A × 0.905, the length of the
unnormalised mean vector). So "average the seeds" and "average the per-seed similarities" are one method, not two.</p>
<p><b>A: 19 of the top 20 are solar farms, 1 is a false positive.</b> Hit #15 (score 0.933, 4 ha, near Surprise AZ) is a freeway shoulder with a
power line next to a golf-course subdivision; nothing solar there. Every other chip shows panels. But note what "solar farm" means here:</p>
<ul>
<li><b>7 hits are on the seeds' own complexes</b>, just more than 1 km from the seed cell (Agua Caliente #5 #7 #14, Mesquite #9 #10, Copper Mountain #13,
Desert Sunlight #19). The 1 km rule does not separate a hit from a farm that is 3–10 km across; the "nearest seed" column shows this.</li>
<li><b>12 hits are farms that were not seeded</b>: the large farm cluster near Primm NV (#1 #2 #11, three hits on one ~800 ha complex 45 km from Copper Mountain),
the farms near Moapa NV (#3 #12 #16 #17, 85 km from any seed), a farm near Blythe CA (#4), one near Gila Bend AZ (#8), two more Antelope Valley farms (#6 #18)
and a light-module farm near Buckeye AZ (#20).</li>
</ul>
<p><b>C (max-sim, nearest seed wins): all 20 hits are on the seed farms themselves</b> (1.0–3.1 km from a seed), and its score curve stays above 0.94 out
to rank 200. Taking the best single seed rewards "identical to one seed" over "solar-like in general", so it keeps returning the rest of the seed farms.
For discovery it is worse than averaging; it would only help if the exclusion radius were the whole seed farm.</p>
<p><b>What the seeds' own similarities say.</b> The coastal Californian pair (Topaz, CVSR) scores 0.97 with each other but only 0.68–0.81 with the desert farms,
and the desert farms score 0.88–0.95 among themselves. The average vector therefore leans towards the desert style (6 of 8 seeds), and none of the 20 hits is in
the Carrizo Plain or the Central Valley. Whether that is because there are no other big farms there in this box or because the average is desert-biased is not
decided by this test; a per-region look, or more seeds from non-desert farms (OSM), would settle it.</p>
<p><b>Scale of the numbers.</b> The score histogram shows that of {n:,} land cells only a tiny tail sits above 0.9; the top-200 curve for A drops from 0.96 to 0.89.
The false positive at 0.933 sits inside the range of true hits, so a score cut alone will not remove it; negatives are needed (the probe design).</p>
<p><b>Next steps this suggests.</b> (1) exclude the whole seed object, not a 1 km disc, so the top 20 are 20 different farms; (2) seed from OSM solar polygons across
many regions instead of 8 hand-picked cells; (3) count the hits against OSM to get precision at 20/50/100 instead of eyeballing; (4) repeat for a different
concept (greenhouses, quarries) to see whether the behaviour is solar-specific.</p>
</body></html>""".replace("{n:,}", f"{d['n_cells']:,}"))
(OUT / "test4_report.html").write_text("\n".join(P))
print("wrote", OUT / "test4_report.html")
