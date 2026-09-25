"""Build out/test6_report.html (self-contained) from out/test6_seeds.json and out/test6_airports.json."""
import sys, base64, html, json
sys.path.insert(0, "../first-tests")
import numpy as np
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
import aef, osm

OUT = aef.HERE.parent / "first-osm-tests" / "out"
S = json.load(open(OUT / "test6_seeds.json")); D = json.load(open(OUT / "test6_airports.json"))
BLUE, ORANGE, AQUA, YELLOW, GREY = "#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#9a9a9a"
seeds, objs = S["seeds"], D["objects"]
SHOW, TABLE = 30, 100


def apple(lat, lon): return f"https://maps.apple.com/?ll={lat:.5f},{lon:.5f}&z=14&t=k"
def links(lat, lon):
    return (f'<a href="{aef.gmaps_link(lat, lon, 6000)}" target="_blank">Google Maps</a> · <a href="{apple(lat, lon)}" target="_blank">Apple Maps</a> · '
            f'<a href="{aef.gearth_link(lat, lon, 6000)}" target="_blank">Google Earth</a>')
def chip(lat, lon, title, sub="", half_km=2.5, px=220, cls="chip"):
    return (f'<figure class="{cls}" style="width:{px}px"><div class="img" style="width:{px}px;height:{px}px"><img loading="lazy" '
            f'src="{aef.esri_chip_url(lat, lon, half_km, 400)}" alt="" style="width:{px}px;height:{px}px"><div class="cross"></div></div>'
            f'<figcaption><b>{html.escape(title)}</b><br>{sub}<br><code>{lat:.4f}, {lon:.4f}</code> · {2*half_km:.0f} km wide<br>{links(lat, lon)}</figcaption></figure>')
def table(rows, header):
    return ("<table><thead><tr>" + "".join(f"<th>{c}</th>" for c in header) + "</tr></thead><tbody>"
            + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</tbody></table>")
def b64(name): return base64.b64encode((OUT / name).read_bytes()).decode()
def chip_half(km2_or_ha, ha=True):
    a = km2_or_ha / 100 if ha else km2_or_ha
    return float(np.clip(0.9 * np.sqrt(a) + 1.0, 1.5, 6.0))
def match_txt(o):
    return (f"OSM: {html.escape(str(o['match_name']))} ({o['match_cls']}, {o['match_km']:.1f} km)" if o["match"] else "no OSM aerodrome within 3 km")

plt.rcParams.update({"font.family": "sans-serif", "font.size": 11, "axes.edgecolor": "#bbb", "axes.labelcolor": "#333",
                     "xtick.color": "#555", "ytick.color": "#555", "figure.facecolor": "#fcfcfb", "axes.facecolor": "#fcfcfb"})

# strategy comparison
fig, ax = plt.subplots(figsize=(8, 2.8))
names = [f"{st}" for st in S["strategies"]]; med = [S["comparison"][st]["loo_median"] for st in S["strategies"]]
ax.barh(names, med, color=[BLUE if st == S["chosen"] else GREY for st in S["strategies"]], height=0.5)
for i, st in enumerate(S["strategies"]):
    c = S["comparison"][st]; ax.text(med[i] + 0.3, i, f"median LOO rank {med[i]:.0f} · top-1 {c['loo_top1']}/{len(seeds)} · top-5 {c['loo_top5']}/{len(seeds)} · not in top 40: {c['loo_unfound']} · cohesion {c['cohesion']:.2f}", va="center", fontsize=8, color="#444")
ax.invert_yaxis(); ax.set_xlim(0, max(med) * 3 + 2); ax.set_xlabel("median leave-one-out rank of the seed airport within its own tile (lower is better)")
ax.grid(color="#eee", axis="x"); ax.spines[["top", "right"]].set_visible(False)
ax.set_title("Which way of turning an OSM airport into a seed vector works best?", loc="left", fontsize=11)
fig.tight_layout(); fig.savefig(OUT / "test6_strategies.png", dpi=150); plt.close(fig)

# score by rank
band = None
fig, ax = plt.subplots(figsize=(8, 4.2))
top = objs[:300]
ax.plot([o["rank"] for o in top], [o["max"] for o in top], color=BLUE, lw=2, label="object max score")
ax.plot([o["rank"] for o in top], [o["mean"] for o in top], color=ORANGE, lw=2, label="object mean score")
for o in top:
    if o["match"]: ax.plot(o["rank"], o["max"], ".", color=AQUA, ms=5)
ax.plot([], [], ".", color=AQUA, ms=8, label="max score of objects with an OSM aerodrome within 3 km")
ax.axvline(SHOW, color="#999", lw=1, ls="--"); ax.text(SHOW + 2, ax.get_ylim()[0] + 0.003, f"top {SHOW}", color="#666")
ax.set_xlabel("rank of object (seed airports excluded, objects ≥ 1 km apart)"); ax.set_ylabel("cosine to mean seed vector")
ax.grid(color="#eee"); ax.spines[["top", "right"]].set_visible(False); ax.legend(frameon=False, fontsize=9)
ax.set_title("Score by rank for the top 300 objects", loc="left", fontsize=11)
fig.tight_layout(); fig.savefig(OUT / "test6_curve.png", dpi=150); plt.close(fig)

# histogram
fig, ax = plt.subplots(figsize=(8, 4.2))
centers = (np.array(D["hist_bins"][:-1]) + np.array(D["hist_bins"][1:])) / 2
ax.plot(centers, np.array(D["hist"]) + 1, color=BLUE, lw=2)
for k, (n, v) in enumerate(D["frac_above"].items()):
    ax.axvline(v["score"], color="#999", lw=1, ls="--"); ax.text(v["score"], 10 ** (5.8 - 1.3 * k), f"  #{n}: {v['score']:.3f}\n  {v['frac_cells']*100:.5f}% of cells above", fontsize=8, color="#444")
ax.set_yscale("log"); ax.set_xlim(-0.2, 1.0); ax.set_xlabel("cosine of a cell to the mean seed vector"); ax.set_ylabel("number of 80 m cells (log)")
ax.grid(color="#eee"); ax.spines[["top", "right"]].set_visible(False)
ax.set_title(f"Score distribution over all {D['n_cells']/1e6:.0f} million land cells of the contiguous US", loc="left", fontsize=11)
fig.tight_layout(); fig.savefig(OUT / "test6_hist.png", dpi=150); plt.close(fig)

# precision / recall vs K
fig, ax = plt.subplots(figsize=(8, 4.2))
Ks = sorted(int(k) for k in D["precision"])
ax.plot(Ks, [(D["precision"][str(K)]["IATA"] + D["precision"][str(K)]["ICAO-only"] + D["precision"][str(K)]["other aerodrome"]) for K in Ks], "-o", color=BLUE, lw=2, ms=6, label="precision@K: share of top-K objects within 3 km of any OSM aerodrome (excl. heliports/closed)")
for c, col in (("IATA", AQUA), ("ICAO-only", ORANGE)):
    r = D["recall"][c]; ks = sorted(int(k) for k in r["at"])
    ax.plot(ks, [r["at"][str(k)] for k in ks], "-o", color=col, lw=2, ms=6, label=f"recall@K: share of the {r['n']} non-seed {c} airports with a top-K object within 3 km")
ax.set_xscale("log"); ax.set_ylim(0, 1); ax.set_xlabel("K (number of top objects considered, log)"); ax.set_ylabel("fraction")
ax.grid(color="#eee"); ax.spines[["top", "right"]].set_visible(False); ax.legend(frameon=False, fontsize=8, loc="best")
ax.set_title("Precision and recall against OpenStreetMap", loc="left", fontsize=11)
fig.tight_layout(); fig.savefig(OUT / "test6_pr.png", dpi=150); plt.close(fig)

# map
fig, ax = plt.subplots(figsize=(9, 5.2))
ax.scatter([o["lon"] for o in top if not o["match"]], [o["lat"] for o in top if not o["match"]], s=14, color=ORANGE, label="top-300 object, no OSM aerodrome within 3 km", zorder=3)
ax.scatter([o["lon"] for o in top if o["match"]], [o["lat"] for o in top if o["match"]], s=14, color=AQUA, label="top-300 object matching an OSM aerodrome", zorder=3)
ax.scatter([s["lon"] for s in seeds], [s["lat"] for s in seeds], s=40, marker="^", color=BLUE, label=f"{len(seeds)} OSM seed airports", zorder=4)
ax.set_xlim(-126, -66); ax.set_ylim(24, 50); ax.set_aspect(1.3); ax.set_xlabel("longitude"); ax.set_ylabel("latitude")
ax.grid(color="#eee"); ax.spines[["top", "right"]].set_visible(False); ax.legend(frameon=False, fontsize=8, loc="lower left")
ax.set_title("Where the seeds and the top 300 objects are", loc="left", fontsize=11)
fig.tight_layout(); fig.savefig(OUT / "test6_map.png", dpi=150); plt.close(fig)

# ---------------- html ----------------
km2 = D["n_cells"] * 0.0064
ac = D["aerodrome_counts"]
comp_rows = [[st + (" (chosen)" if st == S["chosen"] else ""), f"{c['cohesion']:.3f}", f"{c['min_to_q']:.3f} / {c['mean_to_q']:.3f}", f"{c['loo_median']:.0f}", f"{c['loo_top1']} / {c['loo_top5']} / {c['loo_unfound']}"]
             for st, c in ((st, S["comparison"][st]) for st in S["strategies"])]
H = [f"""<!doctype html><html><head><meta charset="utf-8"><title>Test 6: OSM-seeded airport search, contiguous US</title>
<style>
body{{font:15px/1.45 -apple-system,Helvetica,Arial,sans-serif;max-width:1280px;margin:24px auto;padding:0 16px;color:#222;background:#fff}}
h2{{margin-top:44px;border-top:2px solid #ddd;padding-top:16px}} h3{{margin-top:28px}}
table{{border-collapse:collapse;margin:12px 0;font-size:13px}} th,td{{border:1px solid #ccc;padding:3px 6px;text-align:left;vertical-align:top}}
th{{background:#f3f3f3}} code{{background:#f4f4f4;padding:1px 4px}}
.chips{{display:flex;flex-wrap:wrap;gap:10px}} .chip{{margin:0;font-size:12px}} .seed{{margin:0;font-size:11px}}
.img{{position:relative;background:#eee}} .img img{{display:block}}
.cross{{position:absolute;left:50%;top:50%;width:18px;height:18px;margin:-9px 0 0 -9px;border:2px solid #ff0;border-radius:50%;box-shadow:0 0 0 1px #000}}
.note{{background:#fff8dc;border-left:4px solid #e0b000;padding:8px 12px;margin:12px 0}}
.ok{{color:#0a7a0a;font-weight:bold}} .no{{color:#b00020;font-weight:bold}}
img.plot{{max-width:100%;border:1px solid #eee}}
</style></head><body>
<h1>Test 6: airports from OpenStreetMap seeds, searched over the whole contiguous US</h1>

<h2>The experiment</h2>
<p><b>Data.</b> Google's AlphaEarth Satellite Embedding V1, year {D['year']}: every 10 m × 10 m patch of land carries a 64-number unit vector describing what
it looked like over that year (optical, radar, elevation, climate, seasonality, with its surroundings). We read the files' built-in 1/8 overview, in which one cell
is the re-normalised mean of the 10 m vectors beneath it (Google's documented procedure), so <b>every cell here is 80 m × 80 m = 0.64 ha</b>. A cell's score is the
cosine between its vector and the query vector: 1.0 identical, 0 unrelated.</p>
<p><b>Region: the contiguous US</b> (48 states; Alaska, Hawaii and territories are not included). Every 2024 tile that touches US land (Natural Earth outline):
<b>{D['n_tiles']} tiles, {D['n_cells']:,} land cells outside the seed airports ≈ {km2:,.0f} km²</b>, read over HTTPS on a laptop in {D['elapsed_s']/3600:.1f} h
({len(D['failed'])} tiles failed to read).</p>
<p><b>Seeds from OpenStreetMap.</b> All <code>aeroway=aerodrome</code> features in the CONUS box were fetched from Overpass in 5°×5° chunks:
<b>{S['n_aerodromes']:,} aerodromes</b> ({', '.join(f'{v:,} {k}' for k, v in ac.items())}; "IATA" = has an IATA code, "ICAO-only" = ICAO code only,
"other" = named or unnamed strips without codes). Candidates for seeds were the {S['n_candidates']:,} mapped as outlines (ways/relations) that are not heliports,
military or closed. The CONUS was split into a 7 × 7 longitude/latitude grid; in each occupied bin the largest airport with an IATA code was taken, and in every
second bin also a mid-sized ICAO-only airport, giving <b>{len(seeds)} seeds</b> with outline areas of {min(s['area_km2'] for s in seeds):.1f}–{max(s['area_km2'] for s in seeds):.1f} km².
No seed was chosen by hand and none was checked before the run; what they look like is shown below.</p>
<p><b>Three ways of turning an airport into a seed vector were tried</b> and judged by numbers before the country-wide run:
S1 the single 80 m cell at the OSM centroid; S2 the mean of the unit vectors of all cells inside the OSM outline; S3 the mean over cells on OSM runways, taxiways and
aprons only. For each strategy we measured cohesion (mean cosine between the seed vectors) and a leave-one-out test: each seed's own airport is searched for in its own
tile with the mean of the other {len(seeds)-1} seeds; the rank of the object that overlaps the airport outline is recorded (41 = not in the tile's top 40).</p>
{table(comp_rows, ["strategy", "cohesion", "cos to mean vector min / mean", "median LOO rank", "LOO top-1 / top-5 / not found"])}
<p><b>Chosen: {S['chosen']}.</b> The query vector is the normalised mean of the {len(seeds)} seed vectors under that strategy.</p>
<p><b>Objects, exclusion, ranking.</b> As in test 5: an object is the connected group of cells scoring within 0.05 of its best cell, with gaps up to 500 m bridged;
the seed airports' OSM outlines (padded by 1 km) are excluded from the search; objects are taken greedily (best remaining cell, grow, remove with a 1 km pad), up to 40
per tile, merged across the country, top 3,000 kept. <b>No threshold, no filtering, no model looking at the pictures.</b></p>
<p><b>Scoring against OSM.</b> Each object is matched to the nearest OSM aerodrome; a match means an aerodrome centroid within {D['match_km']:.0f} km. Precision@K is the share
of the top K objects that match; recall@K the share of non-seed IATA (and ICAO-only) airports that have a top-K object within {D['match_km']:.0f} km.</p>
<p class="note"><b>Caveats for reading the numbers.</b> OSM is incomplete and uneven: a real airfield missing from OSM counts as "no match" here, and a tiny private grass strip
or a heliport counts as an aerodrome. Matching by centroid distance is crude for airports several km wide. Chips are current Esri imagery while embeddings are from 2024.</p>
<p><small>{aef.ATTRIBUTION} {osm.OSM_ATTRIBUTION}</small></p>

<h2>The {len(seeds)} seeds, as chosen from OSM (ring = OSM centroid; chip width follows the outline size)</h2>
<div class="chips">{''.join(chip(s['lat'], s['lon'], f"{i+1}. {s['name']}", f"{s['iata'] or ''} {s['icao'] or ''} · {s['area_km2']:.1f} km² · LOO rank {s['loo_rank'][S['chosen']] or '>40'}", chip_half(s['area_km2'], ha=False), 150, "seed") for i, s in enumerate(seeds))}</div>

<h2>Plots</h2>
<img class="plot" src="data:image/png;base64,{b64('test6_strategies.png')}"><br><br>
<img class="plot" src="data:image/png;base64,{b64('test6_curve.png')}"><br><br>
<img class="plot" src="data:image/png;base64,{b64('test6_hist.png')}"><br><br>
<img class="plot" src="data:image/png;base64,{b64('test6_pr.png')}"><br><br>
<img class="plot" src="data:image/png;base64,{b64('test6_map.png')}">

<h2>Precision and recall against OSM</h2>
{table([[K] + [f"{D['precision'][str(K)][c]*100:.0f}%" for c in ["IATA", "ICAO-only", "other aerodrome", "heliport/closed", "no match"]] for K in Ks],
       ["top K objects", "IATA airport", "ICAO-only airport", "other aerodrome", "heliport / closed", "no OSM aerodrome within 3 km"])}
{table([[c, v['n']] + [f"{v['at'][str(k)]*100:.1f}%" for k in sorted(int(k) for k in v['at'])] for c, v in D['recall'].items()],
       ["airports (non-seed)", "count"] + [f"found in top {k}" for k in sorted(int(k) for k in D['recall']['IATA']['at'])])}

<h2>Top {SHOW} objects</h2>
{table([[o['rank'], f"{o['max']:.3f}", f"{o['mean']:.3f}", f"{o['ha']:,.0f}", f"{o['lat']:.4f}, {o['lon']:.4f}", o['zone'],
         f"<span class='{'ok' if o['match'] else 'no'}'>{match_txt(o)}</span>", links(o['lat'], o['lon'])] for o in objs[:SHOW]],
       ["rank", "max", "mean", "area ha", "centroid", "zone", "OSM match", "open"])}
<div class="chips">{''.join(chip(o['lat'], o['lon'], f"#{o['rank']}  max {o['max']:.3f}", f"{o['ha']:,.0f} ha · {match_txt(o)}", chip_half(o['ha']), 220) for o in objs[:SHOW])}</div>

<h2>Objects {SHOW+1}–{TABLE}</h2>
{table([[o['rank'], f"{o['max']:.3f}", f"{o['ha']:,.0f}", f"{o['lat']:.4f}, {o['lon']:.4f}", f"<span class='{'ok' if o['match'] else 'no'}'>{match_txt(o)}</span>", links(o['lat'], o['lon'])] for o in objs[SHOW:TABLE]],
       ["rank", "max", "area ha", "centroid", "OSM match", "open"])}
"""]
READING = (OUT / "test6_reading.html").read_text() if (OUT / "test6_reading.html").exists() else "<p>(reading not written yet)</p>"
H.append(f"<h2>Reading the results (written after checking the top-{SHOW} chips by eye)</h2>{READING}</body></html>")
(OUT / "test6_report.html").write_text("\n".join(H))
print("wrote", OUT / "test6_report.html")
