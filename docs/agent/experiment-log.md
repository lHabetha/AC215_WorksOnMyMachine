# Agent experiment log

One place for every change to the search agent's loop and what it did to the benchmark. Benchmark: `scripts/bench.py`
(metric: decision D37; truth `89ed6b275b`). Each run lives in `bench-runs/<run>` (S3 `lab/luka/bench/runs/`) and in
W&B `earthgrep/earthgrep-bench`. Spend is Luca's Anthropic key, budget $75.

Numbers are macro means over the queries of the set: **20** = the full set, 3 repeats; **23** = the full set plus the
three `all_*` recall queries (D38: "All x in y" asks for every match, so up to 500 results; truth version
`857983a39e`, the same files plus their entries), from the `final` run on; **SEED** = the 8 queries where
the seed problem lives (golf_ma as the regression guard, solar_tx, airports_co, quarry_vt, nuclear_fr, military_nv,
military_fr_ges, prison_tx), 2 repeats. P = precision of the shown places, R = recall against held-out truth, R-ceil =
shown / held-out (the most recall k allows), P-yes = precision of the places Haiku labelled yes. A change counts when it
moves a query by more than that query's spread over the repeats (about 0.1; 0.3–0.5 for military and landfill).

## Runs

| date | run | build | set | change | P | R | R-ceil | P-yes | min/prompt | $/prompt | kept |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 9 Nov | baseline-r2 | 8bb624b | 20 x 3 | none | 0.50 | 0.12 | 0.28 | 0.79 | 2.3 | 0.25 | reference |
| 9 Nov | baseline-r2, SEED rows | 8bb624b | SEED x 3 | none | 0.52 | 0.06 | 0.47* | 0.76 | 2.8 | 0.30 | reference |
| 10 Nov | seeds | 301347e | SEED x 2 | E1 + E1b + E1c + E2 + E3 (prompt v1) | 0.45 | 0.07 | 0.34 | 0.72 | 3.4 | 0.30 | all, see E1–E3 |
| 10 Nov | censorv2 | e556cf5 | nuclear_fr, military_nv, military_fr_ges x 2 | E1 prompt v2 | 0.34 | 0.03 | 0.63 | 0.58 | 4.6 | 0.33 | v2, see E1 |
| 10 Nov | final, 20 rows | 77e3e02 | 20 x 3 | E1 v2 + E1b + E1c + E2 + E3 | 0.46 | 0.13 | 0.32 | 0.76 | 2.8 | 0.25 | see Final |
| 10 Nov | final, all_* rows | 77e3e02 | 3 x 3 | same, "All x in y" | 0.74 | 0.48 | 0.80 | 0.90 | 4.4 | 0.39 | see Recall queries |
| 10 Nov | e2off | 06051d4 | datacenter_va, solar_ma, landfill_oh, quarry_vt x 3 | E2 off | 0.46 | 0.13 | 0.30 | 0.59 | 1.2 | 0.16 | E2 off, see E2 bisect |
| 10 Nov | e2offmil | 06051d4 | military_nv, military_fr_ges x 2 | E2 off | 0.23 | 0.03 | 0.38 | – | 5.0 | 0.33 | E2 off confirmed |
| 11 Nov | showfix | f7dc2f7 | airports_co, airports_fr_bre, military_nv, marina_ma x 2 | finalize keeps the agent's show | 0.68 | 0.20 | 0.69 | 0.80 | 2.6 | 0.27 | kept, see Loop collapse |
| 11 Nov | resultbox | afe2164 | same 4 queries x 2 | checker: a result's box is a part of the thing | 0.57 | 0.19 | 0.81 | 0.63 | 1.6 | 0.22 | kept, see Result box |
| 11 Nov | hideno | 4683c2b | same 4 queries x 2 | default show hides likely_no | 0.70 | 0.14 | 0.68 | 0.71 | 2.1 | 0.25 | reverted before the merge to main (results over precision), see Default show |
| 11 Nov | anthony | 722deb7 | bench_anthony, 6 x 2 | none (first run; `main` merged in) | – | – | – | – | 1.2 | 0.15 | reference, see findings.md |

Macro means skip the rows that show nothing (precision undefined), so a run that collapses more often is not
punished in P; the per-query tables give the mean number of places shown. *The baseline rows were scored before
R-ceil existed; its value uses the held-out count of the one rescored repeat.

Spend so far: $21.01 before this phase (incl. the 5 Nov rule-only run and smoke tests); R0 $0.5; seeds $4.78; censorv2 $2.01; a cancelled first `final` run (3 rows, $0.46) and two `all_golf_ma` tests ($0.14 before and $0.26 after the set_scope doc change). showfix $2.13; resultbox $1.73 (its first launch ran no prompt, $0); hideno $2.01; anthony $1.76 (11 of 12 pass; Anthony's six year and change queries, no truth, `findings.md`). `bench.py spend` on the VM after anthony: $57.61 of $75. Total before hideno, on 11 Nov (`bench.py spend`): $53.85 of $75. The offline re-checks for Result box (about $0.40 of Haiku calls on the same key) are not in `bench.py spend`: about $54.25 in all.

## Baseline readings (9 Nov)

- Recall mostly measures k = 100: golf_ma shows 82 places against 340 truth objects (ceiling 0.24, got 0.19). Precision
  is the seed signal. k stays as it is (Luca, 10 Nov).
- Seed finding fails upstream on the hard concepts. Examples accepted: military_nv 7 of 152, military_fr_ges 4 of 120,
  nuclear_fr 11 of 45, prison_tx 15 of 59, airports_co 29 of 87.
- Haiku is right when it says yes (P-yes 0.8–1.0) and wrong when imagery is censored: real French plants (Penly,
  Gravelines, Chinon, Golfech, Tricastin) came back sure_no as "dense urban blocks" or "rubble".
- Chips are at most 2 km wide around the centroid, so large outlines (7.6 km airport, 5 km military parcels) show their
  middle, not the thing.
- OSM candidates are a random sample: `landuse=military` gives motor pools and range parcels; `aeroway=aerodrome` gives
  grass strips.
- nuclear_fr has 3 held-out plants: judge it on precision and on what is shown, not on recall.

## Experiments

### E1 censored-imagery rule (checker prompt)

Problem: IGN pixelates nuclear and military sites; Haiku reads the patch as the ground. Change: one paragraph in
`v2/prompts/check_system.md` (a censored patch at a sensitive site is evidence for it: likely_yes, seen limited,
reason "censored: ..."; at a non-sensitive thing it is likely_no). If Haiku still says unsure on a censored chip of a
chip, the checker looks once more at twice the width (`check_censored_retry`, Luca 10 Nov: the blurry case may take
longer): the pixelated patch fills the first image, the second shows the river, switchyard or fence line around it.
If that is still unsure and the place is a trusted-source example (OSM, Wikidata, geocoded place), code labels it
likely_yes (`checking.lenient`, like the existing coarse-image rule): the source vouches for it.
Offline test R0 (10 Nov, `check_calibration --concept nuclear_fr --concept military_fr --points --levels naip --n 25`
in the lab's agents container, $0.04 per variant): real sites labelled yes, out of 19 nuclear / 16 military OSM
polygons and the same places as points; look-alikes (gas and coal plants, industrial land, universities) labelled yes.

| prompt | nuclear polygon | nuclear point | military polygon | military point | look-alikes yes |
|---|---|---|---|---|---|
| old (baseline) | 7 | 3 | 3 | 1 | 0 of 44 |
| v1: rule as planned | 9 | 5 | 4 | 3 | 0 of 44 |
| v2: + what censoring looks like, unsure not sure_no without surroundings | 12 | 7 | 5 | 5 | 0 of 44 |

v1 still read the IGN mosaic as "quarry-like", "rubble", "pale blocks"; v2 describes the mosaic (uniform blocks,
hard straight edges, no roads or shadows of its own) and names what it is not. Kept: v2. The remaining nuclear
misses are chips where the whole image is pixelated or the point lands beside the plant.
Bench: the `seeds` run (10 Nov, prompt v1 + E1b + E1c, with E2 and E3 in the same build; E1–E3 were run together to
save budget and would be bisected only on a regression). Examples accepted, baseline rescored repeat -> seeds repeats:

| query | baseline | seeds #0 | seeds #1 | "censored:" examples accepted |
|---|---|---|---|---|
| nuclear_fr | 11 of 45 (24 %) | 18 of 47 (38 %) | 17 of 48 (35 %) | 2 -> 11, 9 |
| military_fr_ges | 4 of 120 (3 %) | 14 of 55 (25 %) | 14 of 60 (23 %) | 0 -> 1, 0 |
| military_nv | 7 of 152 (5 %) | 10 of 100 (10 %) | 21 of 100 (21 %) | 0 -> 1, 0 |
| prison_tx | 15 of 59 (25 %) | 23 of 49 (47 %) | 34 of 59 (58 %) | 0 |
| airports_co | 29 of 87 (33 %) | 29 of 60 (48 %) | 23 of 50 (46 %) | 0 |
| golf_ma, quarry_vt | 20 of 20, 27 of 30 | 20 of 20, 28 of 30 | same | 0 |

The seed problem is fixed on nuclear_fr (Penly, Gravelines, Chinon and the other censored plants are now accepted as
"censored: ..."), but what is shown did not improve: with 18 good examples the 40 m search still returns industrial
estates and ports (P 0.03, 34 shown, 1 hit; the second repeat showed nothing). That is the embedding at 40 m, not
the seeds (held-out is 2 plants, so recall says nothing here).
Bench of prompt v2 (`censorv2`, the three censored queries x 2, $2.01; the macro row above is over these three slow
queries only, so its time and P-yes are not comparable with the SEED rows): nuclear_fr examples accepted 38 % / 35 %
(v1) -> 53 % / 52 % (16 of 30, 25 of 48), "censored:" examples accepted 11 / 9 -> 11 / 18; military_fr_ges 25 % /
23 % -> 20 % / 28 %, military_nv 10 % / 21 % -> 12 % / 6 %. Shown precision per repeat: nuclear_fr 0.33, 0 (3 and 1
shown; the agent fell back to 320 m and still found industrial sites), military_nv 0.59, 0.08 (baseline 0–0.92),
military_fr_ges 0.24, 0.80 (baseline 0.33–0.83). Nothing beyond the spread. Decision: kept, v2 replaces v1.

### E2 size-ranked OSM candidates (find_examples)

Problem: random OSM sample with no size filter. Change: ask for 3x the candidates and keep the ones whose outline size
is nearest the concept card's typical size; points after polygons.
Bench (`seeds`, with E1 and E3): example acceptance rose on every hard concept (table under E1): military_nv 5 % ->
10–21 % (3,000 m typical: ranges and bases instead of motor pools and range parcels), military_fr_ges 3 % -> 24 %,
prison_tx 25 % -> 52 %, airports_co 33 % -> 47 %. Shown precision per query, baseline mean (min–max over 3) -> seeds
mean (over 2): golf_ma 0.89 -> 0.93, quarry_vt 0.52 -> 0.57, military_fr_ges 0.54 (0.33–0.83) -> 0.47 (0.30–0.63),
military_nv 0.39 (0–0.92) -> 0.22 (one of two repeats showed nothing), airports_co 0.98 (one repeat; two showed
nothing) -> 0.69 (0.38–1.0, 15 shown on average against 29), solar_tx 0.82 -> 0.66 (0.32–1.0, 1 and 19 shown),
prison_tx 0 -> 0 (the search returns schools and industrial yards; Haiku says yes to none; a search-signal failure
like wastewater). Every move is within that query's spread. Time per prompt 2.8 -> 3.4 min (only the kept candidates are
checked, so the extra time is the wider chips and the second looks on censored chips); cost unchanged at $0.30. Decision: kept; the seed problem it targets is measured
directly by example acceptance, and nothing regressed beyond its spread.

### E3 4 km chips for large outlines

Problem: 2 km chip cap around the centroid. Change: `CHIP_MAX_M` / `MAX_SIZE_M` 2000 -> 4000 (1024 px, 3.9 m per
pixel; the coarse-image cap still applies).
Bench (`seeds`, with E1 and E2): not separable from E2 in this run. airports_co's accepted examples now include
the large fields (Colorado Air and Space Port was rejected at 2 km). Decision: kept with E2.

### Recall queries: "All x in y" (three `all_*` queries, Luca 10 Nov)

Three queries ask for every match on concepts whose search works: all_golf_ma, all_solar_es_ext, all_cemetery_ri
(same truth as the base query). A $0.14 test showed the agent kept the default 100 and offered to raise it, so the
set_scope tool doc now says "all", "every" or a number in the request sets `potential_results` (77e3e02). Test row
after that change (all_golf_ma, $0.26, 2.3 min): 500 results, 319 labelled yes-ish, **250 shown** (the show tool's
cap; the export carries all 500), P 0.94, R 0.63 (base query at 100: 0.21), ceiling 0.81. So with "all" the recall
ceiling is set by the 250-place show cap, not by k.

### Final run (10 Nov, 23 x 3, $18.56, 3.4 h; build 77e3e02 = E1 v2 + E1b + E1c + E2 + E3 + the set_scope "all" line)

Against the baseline on the 20 base queries (macro means, baseline -> final): P 0.50 -> 0.46, R 0.12 -> 0.13, P-yes
0.79 -> 0.76, 2.3 -> 2.8 min per prompt, $0.25 per prompt both. Rows that showed nothing: 3 of 60 -> 7 of 60
(airports_co x2, military_nv x2, prison_tx x2, nuclear_fr), the loop-collapse pattern below; macro P skips them, so
the drop in P is not the collapses. Per query (mean over 3 repeats; `~` = within the baseline's spread):

| query | P base -> final | R base -> final | shown | examples accepted (final) |
|---|---|---|---|---|
| golf_ma | 0.89 -> 0.93 | 0.19 -> 0.20 | 82 -> 91 | 60 of 60 |
| golf_fr_idf | 0.87 -> 0.84 ~ | 0.72 -> 0.66 | 73 -> 70 | 60 of 60 |
| solar_ma | 0.78 -> 0.71 | 0.12 -> 0.09 | 90 -> 83 | 42 of 60 |
| solar_tx | 0.82 -> 0.75 ~ | 0.02 -> 0.01 ~ | 8 -> 21 | 91 of 218 |
| solar_es_ext | 0.85 -> 0.84 ~ | 0.19 -> 0.21 | 97 -> 96 | 49 of 60 |
| airports_co | 0.98 -> 0.67 (one row shown each) | 0.02 -> 0.01 ~ | 29 -> 1 | 65 of 100 |
| airports_fr_bre | 0.71 -> 0.64 ~ | 0.06 -> 0.22 | 27 -> 6 | 90 of 122 |
| camp_vt, camp_fr_cvl | 0.01 -> 0, 0.05 -> 0.05 ~ | 0 | | canopy; unchanged |
| quarry_vt | 0.52 -> 0.45 ~ | 0.19 -> 0.19 ~ | 85 -> 85 | 77 of 80 |
| quarry_es_gal | 0.70 -> 0.80 | 0.09 -> 0.18 ~ | 48 -> 85 | 52 of 60 |
| nuclear_fr | 0.00 -> 0.25 ~ | 0 | 2 -> 3 | 84 of 163 (baseline 11 of 45) |
| military_nv | 0.39 -> 0.00 ~ (one row, 2 shown) | 0.01 -> 0 ~ | 53 -> 1 | 33 of 308 (7 of 152) |
| military_fr_ges | 0.54 -> 0.44 ~ | 0.04 -> 0.03 ~ | 41 -> 37 | 42 of 188 (4 of 120) |
| cemetery_ri | 0.74 -> 0.73 ~ | 0.23 -> 0.34 ~ | 36 -> 51 | 12 of 60 |
| landfill_oh | 0.30 -> 0.18 ~ | 0.04 -> 0.04 ~ | 54 -> 77 | 45 of 80 |
| marina_ma | 0.41 -> 0.47 ~ | 0.31 -> 0.22 | 44 -> 37 | 86 of 90 |
| prison_tx | 0 -> 0 ~ | 0 | 24 -> 0 | 63 of 118 (15 of 59) |
| wastewater_nj | 0.04 -> 0.10 ~ | 0 -> 0.02 ~ | 11 -> 12 | 94 of 100 |
| datacenter_va | 0.49 -> 0.27 | 0.25 -> 0.12 ~ | 76 -> 65 | 56 of 94 |

Recall queries (3 repeats each): all_golf_ma P 0.95, R 0.63 (base query 0.20); all_solar_es_ext P 0.83, R 0.58
(0.21); all_cemetery_ri P 0.44, R 0.22 (0.34 at 100: the 500 results reach into look-alikes and two repeats showed
57 and 102 places only). Macro over the three: P 0.74, R 0.48, ceiling 0.80, 4.4 min and $0.39 per prompt.

Reading: example acceptance is up on every hard concept, as in the SEED run, and nuclear_fr shows real plants in one
repeat (P 0.25 mean, 0.50 in that row). Shown precision did not follow, and two queries lost precision beyond their
spread with the same accepted examples in all three repeats: datacenter_va 0.49 -> 0.27 and solar_ma 0.78 -> 0.71
(P-yes 0.78 -> 0.70). Size picking makes the OSM examples deterministic and all of one size, which can anchor the
seed mean on mid-size objects. Bisect: `AGENT_EXAMPLES_SIZED=false` (E2 off, everything else on) on datacenter_va,
solar_ma, landfill_oh, quarry_vt; result below.

### E2 bisect (`e2off`, 10 Nov, 4 queries x 3, $1.91; build 06051d4 = final with AGENT_EXAMPLES_SIZED=false)

| query | baseline | final (E2 on) | E2 off | examples accepted, E2 on -> off |
|---|---|---|---|---|
| solar_ma | 0.78 (0.78–0.78) | 0.71 (0.70–0.72) | 0.80 (0.79–0.81) | 70 % -> 83 % |
| datacenter_va | 0.49 (0.41–0.58) | 0.27 (0.19–0.36) | 0.41 (0.31–0.56) | 60 % -> 63 % |
| quarry_vt | 0.52 (0.43–0.63) | 0.45 (0.44–0.46) | 0.52 (0.43–0.69) | 96 % -> 80 % |
| landfill_oh | 0.30 (0.07–0.61) | 0.18 (0.14–0.21) | 0.11 (0.03–0.25) | noise either way |

Turning E2 off brings solar_ma, datacenter_va and quarry_vt back to the baseline. Picking the candidates nearest
one size makes the OSM examples the same in every repeat and all of one size, and the seed mean then sits on
mid-size objects; the random sample's spread of sizes was a feature. On solar it even lowered example acceptance
(Sonnet's typical size does not match what OSM maps). Decision: E2 off by default (`examples_sized` stays as an
opt-in switch); whether it is worth keeping for the military concepts, where the random sample is motor pools and
range parcels, is answered by `e2offmil` below.

`e2offmil` (military_nv, military_fr_ges x 2, $1.32, E2 off): examples accepted military_nv 10 % (baseline 5 %, E2 on
9–16 %), military_fr_ges 16 % (baseline 3 %, E2 on 22–24 %); shown precision military_fr_ges 0.47, 0.45 (baseline
0.33–0.83), military_nv 0, 0 (15 and 6 shown). Most of the acceptance gain on the military concepts comes from E1
(censoring rule, lenient examples) and E3 (4 km chips), not from E2. **Decision: E1 (prompt v2, E1b, E1c) and E3
kept; E2 off by default, left as the opt-in `AGENT_EXAMPLES_SIZED`.** The lab runs the E2-off build. (11 Nov: the E2
code and its switch were removed before the merge to `main`, since nothing used them; they are in commit e89d8cb.
With the switch off the code path was the same as without E2, so no number in this log changes.)

### Loop collapse: code replaced the round the agent chose (found 11 Nov, fixed in 03897b7)

4 of 16 seeds rows, 7 of 60 final rows and 3 of 60 baseline rows show nothing (nuclear_fr, military_nv, prison_tx,
airports_co). First reading (10 Nov): the agent's last show is a refine round Haiku fully rejected. Reading the
events of the final run (69 rows, $0) gives the cause. In 31 rows the agent called `show(round=N)` for an earlier
round after its last refine and wrote so ("A refinement I discarded"); `finalize()` then showed the latest round on
top, because that round's number was not among the shown ones. The map and the scorer got the discarded round. In 27
of the 31 the replacement has fewer Haiku-yes places. In all 31 the agent's show came after its last search.

Fix: `finalize()` shows the latest round only when no show followed the last search of the message
(`v2/tools/show.py`, `test_finalize_keeps_the_round_the_agent_chose`, show.md line).

Rescored offline, the agent's own show against the show that was scored (final run, 20 base queries x 3). The fix
does not change what the agent does before the final message, so this is what those 60 jobs would have shown:

| | as scored | agent's own show |
|---|---|---|
| macro precision | 0.46 | 0.52 |
| macro precision, rows showing nothing as 0 | 0.43 | 0.51 |
| macro recall | 0.13 | 0.17 |
| rows showing nothing | 7 | 1 |

Per query (mean P, places shown per repeat): airports_co 0.67 [0, 3, 0] -> 0.68 [32, 36, 22]; airports_fr_bre 0.64
[8, 6, 5] -> 0.96 [13, 16, 12]; military_nv 0.00 [0, 0, 3] -> 0.77 [70, 44, 49]; nuclear_fr 0.25 -> 0.46; solar_tx
0.75 [57, 2, 4] -> 0.85 [57, 21, 11]; camp_fr_cvl 0.05 -> 0.16. Two lose precision because the refine round was the
better one and the agent kept the earlier round: marina_ma 0.47 [33, 47, 32] -> 0.23 [65, 69, 64], military_fr_ges
0.44 -> 0.32. prison_tx shows 35 to 42 places at P 0.03 instead of nothing: the search finds no prisons, and now
that is visible. The 12 unaffected queries are unchanged. e2off rows: 3 of 12 replaced (landfill_oh).

Lab rerun on the fixed build (`showfix`, f7dc2f7, 4 queries x 2, 8 of 8 pass, $2.13), against the same four
queries of the final run (x 3):

| | final run | showfix |
|---|---|---|
| macro precision | 0.44 | 0.68 |
| macro precision, rows showing nothing as 0 | 0.33 | 0.68 |
| macro recall | 0.08 | 0.20 |
| rows showing nothing | 4 of 12 | 0 of 8 |

| query | final: P per repeat, shown | showfix: P per repeat, shown |
|---|---|---|
| airports_co | –, 0.67, – [0, 3, 0] | 0.80, 1.00 [5, 7] |
| airports_fr_bre | 0.62, 0.50, 0.80 [8, 6, 5] | 0.71, 0.94 [17, 36] |
| military_nv | –, –, 0.00 [0, 0, 3] | 0.98, 0.35 [49, 34] |
| marina_ma | 0.52, 0.38, 0.50 [33, 47, 32] | 0.31, 0.30 [80, 73] |

The mean over the four (0.68) matches the offline prediction (0.66). Every row has one show event per show
call. In 6 of the 8 rows the agent showed an earlier round after a refine that came out worse, and that round is
what the map and the scorer got. Limits: two repeats, so the spread is wide (military_nv 0.98 and 0.35). airports_co still shows only 5 and 7 places, because
Haiku said yes to 2 of 81 to 100 results per round (the open point below). marina_ma trades precision for recall
as predicted (recall 0.22 -> 0.32): the agent keeps round 1 with more places over a tighter refine.

Open, same analysis: refine is bimodal. 36 of 86 refine rounds have fewer truth hits than the round before and 28
end with no Haiku yes, where Haiku rejects result cells that lie inside the true outline (share of truth-hit
results labelled no: military_nv 72 %, prison_tx 62 %, solar_tx 52 %, airports_co 36 %; golf, quarries, solar_es
2-10 %). Reasons read "grass field beside a runway", "panel rows lie just south, outside the outline": the checker
judges the outlined cell, not the object it is part of, and those labels train the refine. Tested the same day: next section.

### Result box: a search result is judged as a part of the thing (11 Nov, afe2164)

Problem: the open point above. A search result's geometry is the box of matched cells (320 m here), often a patch
inside a much larger thing, and Haiku was asked whether "the outlined place is the thing".
Change: `CheckItem.result` marks a search result (examples are judged as before). Its image line ends "The yellow
box marks a search result." and one paragraph in `check_system.md` says: the box is a patch the search matched,
often smaller than the thing; yes when it lies on the thing or its grounds, also when the defining features lie
outside the box; no when the thing is only nearby.

Offline first (318 results sampled from the final run, bias none, old and new prompt in one process on the same
chips, 636 Haiku calls, $0.18). Yes labels:

| | stored in the final run | old prompt | new wording |
|---|---|---|---|
| scorer hits (156) | 101 | 81 | 108 |
| within 1.5 km of truth (80) | 17 | 17 | 25 |
| farther (82) | 9 | 9 | 10 |

On hits per query, old -> new: airports_co 1 -> 18 of 30, military_nv 9 -> 12 of 30, golf_ma 27 -> 30, quarry_vt
24 -> 27, prison_tx 2 -> 3 of 6, solar_tx 18 -> 18. Unsure on hits 17 -> 1. Noise: two draws of the old prompt differ
in 3 of 156 hits, 1 of 80 near, 1 of 82 far. The 8 new "near" yes are 7 at Nevada airfields and 1 quarry (the
commit message of afe2164 says "all 7"; this line is the right count). A first wording with a golf example gave
hits 80 -> 101, near 16 -> 22, far 10 -> 8 ($0.18); a test forbids naming a searched thing in the system prompt, so
the example became a campus and the check was run again on what ships.
Side finding: the final run's stored airports_co labels (23 of 30 hits yes) came from Sonnet's own second check
with `bias=lenient`. With bias none the old prompt says yes to 1 or 2 of 30. Sonnet already worked around the
problem for airports, at the price of an extra check round, and not for military sites or prisons.

Lab rerun `resultbox` (afe2164, the same four queries x 2 as `showfix`, 8 of 8 pass, $1.73, 12.8 min, W&B
`khsuptoe`). "Yes on hits / misses" = checked results on / off the truth that Haiku labelled yes at their first
check, both repeats:

| query | showfix: yes on hits, on misses | resultbox | showfix: P, R, shown per repeat | resultbox |
|---|---|---|---|---|
| airports_co | 7/55, 1/607 | 109/147, 7/775 | P 0.80, 1.00; R 0.06, 0.10; 5, 7 | P 0.96, 0.92; R 0.17, 0.41; 23, 48 |
| airports_fr_bre | 28/59, 2/425 | 34/43, 1/345 | P 0.71, 0.94; R 0.50, 0.14; 17, 36 | P 1.00, 0.90; R 0.11, 0.14; 6, 40 |
| military_nv | 17/107, 5/478 | 16/83, 33/317 | P 0.98, 0.35; R 0.07, 0.11; 49, 34 | P 0.17, 0.05; R 0.07, 0.03; 63, 59 |
| marina_ma | 46/54, 63/211 | 40/44, 69/136 | P 0.31, 0.30; R 0.34, 0.30; 80, 73 | P 0.28, 0.30; R 0.30, 0.30; 78, 73 |

Macro P 0.68 -> 0.57, R 0.20 -> 0.19, P-yes 0.80 -> 0.63; without military_nv P 0.68 -> 0.73, R 0.24 -> 0.24.

- airports_co: the hypothesis holds. Yes on true results 13 % -> 74 %, on misses 0.2 % -> 0.9 %. The agent shows
  23 and 48 places instead of 5 and 7 at the same precision, recall 0.08 -> 0.29, P-yes 0.95 and 0.97 on 22 and
  37 places (before: 1.00 on 2 and 2). No lenient re-check was used.
- airports_fr_bre: yes on true results 47 % -> 79 %, misses unchanged, P 0.83 -> 0.95. Recall 0.32 -> 0.13 rests on
  one showfix row (0.50); the other three rows are 0.11 to 0.14.
- marina_ma: no effect. Repeat 1 of both runs checked the same places: yes on the 22 hits 19 -> 20, on the 68
  others 34 -> 36. The higher share in the table is showfix repeat 0's extra refine round. Haiku accepts harbours
  the truth (`leisure=marina`) does not hold, before and after.
- military_nv: the drop is not the checker's. The first round is drawn from the examples before any result is
  checked, and it had 11 and 3 scorer hits of 100 (showfix: 60 and 31). Both repeats added Wikidata "military
  base" examples before the first search this time and got airfields. Of the 33 misses labelled yes, 24 lie on
  the airfield of Naval Air Station Fallon, which the truth holds only as OSM points (the results are 450 to
  1,700 m from them), 7 on the airfield beside the Hawthorne Army Depot outline (210 to 680 m outside it; not
  confirmed as depot land), and 2 at civil airports (39.658, -119.874 and 38.998, -119.751; Reno Stead and
  Minden-Tahoe from memory `[verify]`), which are real errors. With NAS Fallon counted as true, P is 0.41 and 0.37
  and P-yes 0.73 and 0.84. On the scorer's own hits the yes share did not move (16 % -> 19 %): bare range land
  shows nothing to recognise.
- New, military_nv repeat 0: the refine round had 69 scorer hits of 100 (range land), Haiku said yes to 8 of
  them, and the agent showed round 1 (11 hits). The truth counts ranges and the card describes bases; that
  mismatch (out of scope) now decides the row.

Decision: kept. Limits: two repeats; military_nv is no clean test either way; prisons and solar farms were only
checked offline (no gain there). Still open: solar_tx check images are NAIP 2022 for a 2025 search with
`volatile: false`; the default show includes `likely_no` places (29 to 34 civil-airport results per military_nv
row came from there).

Incidents, both mine: (1) the first offline re-check ran as a second process in the lab's agents container with
4 km chips 16 at a time, grew to 2.7 GB and was killed by the kernel at 19:00 UTC; the agents container restarted
once and was healthy 3 s later, no job was running. The script now works in batches of 8 with vision concurrency
4, saves after each batch and stops itself above 1.2 GB. (2) The first lab launch passed `--only` with commas, ran
0 prompts and left an empty run `20261111-1419-afe2164-resultbox` (W&B `2ticry4t`, $0).

### Default show without `likely_no` places (offline, 11 Nov, $0)

Question from Result box: the default show hides only `sure_no`, so places Haiku labelled `likely_no` reach the map
and the scorer. What would the rows score without them? Method: no model calls. Each stored row is scored on the
agent's own show (what the fixed `finalize()` shows), then again without its `likely_no` places, then with the yes
places only. The 250-place cap does not interfere: shown places are ordered by tier, `likely_no` last.

| run | view | macro P | macro R | places shown per row | empty rows |
|---|---|---|---|---|---|
| final, 20 queries x 3 (old checker) | default | 0.52 | 0.169 | 57 | 1 |
| | without likely_no | 0.59 | 0.149 | 40 | 1 |
| | yes only | 0.78 (0.72 with empty rows as 0) | 0.140 | 31 | 5 |
| showfix, 4 x 2 (old checker) | default | 0.68 | 0.203 | 38 | 0 |
| | without likely_no | 0.77 | 0.168 | 25 | 0 |
| | yes only | 0.80 | 0.145 | 19 | 0 |
| resultbox, 4 x 2 (new checker) | default | 0.57 | 0.192 | 49 | 0 |
| | without likely_no | 0.62 | 0.173 | 32 | 0 |
| | yes only | 0.63 | 0.173 | 31 | 0 |

Shown places that lie on the truth, by label (final run, all 69 rows): sure_yes 87 % of 2,741, likely_yes 68 % of
647, unsure 24 % of 575, likely_no 24 % of 1,114. Resultbox: yes 57 % of 244, unsure 1 of 9, likely_no 19 % of 137
(showfix: 46 % of 101; a different result set, so only partly the checker).

- Without `likely_no` (final run): P +0.07, R -0.02, 29 % fewer places on the map, no row goes empty. Largest gains:
  airports_co 0.68 -> 0.92, military_fr_ges 0.32 -> 0.54, wastewater_nj 0.14 -> 0.32, cemetery_ri 0.73 -> 0.87.
  Recall is paid by airports_fr_bre 0.78 -> 0.67, cemetery_ri 0.34 -> 0.27, datacenter_va 0.16 -> 0.11 and
  military_nv 0.09 -> 0.06 (77 of its 103 `likely_no` places were on the truth: range land under the old checker).
- `unsure` places are as weak as `likely_no` ones (24 % on the truth). Showing yes only is the larger step:
  P +0.26, R -0.03. Its price: camp_vt shows nothing in all 3 rows and prison_tx shows 1, 1 and 0 places. This
  view is the P-yes column of the Runs table, and the show tool already has it as filter `sure`.
- The baseline run cannot be rescored this way: 45 of its 60 stored rows carry no show event.

Changed on these numbers (4683c2b): `SHOW_TIERS[default]` drops both no tiers, in show, make_file, the API's rebuilt
show and the app's Default filter; `all` still shows every tier. This replaces the app's rule P37 ("default hides
only sure_no"), a product choice between a fuller map and a cleaner one, so it needs Linus's yes before main.

Lab rerun `hideno` (4683c2b, the same four queries x 2 as `resultbox`, 8 of 8 pass, $2.01, 16.4 min, W&B
`vaf3q3px`). The two builds differ only in the filter:

| query | resultbox: P, R, shown per repeat | hideno |
|---|---|---|
| airports_co | P 0.96, 0.92; R 0.17, 0.41; 23, 48 | P 0.96, 0.95; R 0.17, 0.07; 47, 20 |
| airports_fr_bre | P 1.00, 0.90; R 0.11, 0.14; 6, 40 | P 1.00, 0.79; R 0.06, –; 9, 14 |
| military_nv | P 0.17, 0.05; R 0.07, 0.03; 63, 59 | P 0.87, 0.29; R 0.12, 0.05; 54, 45 |
| marina_ma | P 0.28, 0.30; R 0.30, 0.30; 78, 73 | P 0.40, 0.37; R 0.33, 0.29; 55, 54 |

Macro P 0.57 -> 0.70, R 0.19 -> 0.14, R-ceil 0.81 -> 0.68, P-yes 0.63 -> 0.71 (the offline rescore of resultbox
predicted P 0.62, R 0.17). P and P-yes are now nearly the same number, because the default view is the yes places
plus the few `unsure` ones.

- marina_ma is the clean read: one round in every row of both runs, 76 -> 55 places shown, P 0.29 -> 0.39, recall
  unchanged (0.30 -> 0.31). The hidden places were the harbours Haiku doubted.
- military_nv's jump (0.11 -> 0.58) is mostly not the filter: repeat 0 drew a first round on range land (47 of 54
  shown are hits), repeat 1 did not (13 of 45). The spread within this run (0.29 to 0.87) is as wide as the change.
- The recall drop sits in the airports rows and is within their spread (airports_co 0.07 to 0.41 over the four
  rows of both runs). airports_fr_bre repeat 1 used every large truth airfield as an example (held-out 0), so it
  has no recall.

Limits: two repeats, four queries, and two of the four are the noisiest of the set. The offline rescore above (60
rows) is the better estimate of the size: P +0.07, R -0.02.

### E4 recall ceiling in the report ($0)

`recall_ceiling = shown / held_out` per row, macro in `run.json`, a column in W&B and `compare`. No agent change.
