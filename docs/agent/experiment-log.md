# Agent experiment log

One place for every change to the search agent's loop and what it did to the benchmark. Benchmark: `scripts/bench.py`
(metric: decision D37; truth `89ed6b275b`). Each run lives in `bench-runs/<run>` (S3 `lab/luka/bench/runs/`) and in
W&B `earthgrep/earthgrep-bench`. Spend is Luca's Anthropic key, budget $75.

Numbers are macro means over the queries of the set: **20** = the full set, 3 repeats; **SEED** = the 8 queries where
the seed problem lives (golf_ma as the regression guard, solar_tx, airports_co, quarry_vt, nuclear_fr, military_nv,
military_fr_ges, prison_tx), 2 repeats. P = precision of the shown places, R = recall against held-out truth, R-ceil =
shown / held-out (the most recall k allows), P-yes = precision of the places Haiku labelled yes. A change counts when it
moves a query by more than that query's spread over the repeats (about 0.1; 0.3–0.5 for military and landfill).

## Runs

| date | run | build | set | change | P | R | R-ceil | P-yes | min/prompt | $/prompt | kept |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 9 Nov | baseline-r2 | 8bb624b | 20 x 3 | none | 0.50 | 0.12 | 0.28 | 0.79 | 2.3 | 0.25 | reference |
| 9 Nov | baseline-r2, SEED rows | 8bb624b | SEED x 3 | none | 0.48 | 0.06 | 0.36 | 0.82 | 2.8 | 0.30 | reference |

Spend so far: $21.01 (incl. the 5 Nov rule-only run and smoke tests).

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
Bench (R1): pending. Decision: pending.

### E2 size-ranked OSM candidates (find_examples)

Problem: random OSM sample with no size filter. Change: ask for 3x the candidates and keep the ones whose outline size
is nearest the concept card's typical size; points after polygons.
Bench (R2): pending. Decision: pending.

### E3 4 km chips for large outlines

Problem: 2 km chip cap around the centroid. Change: `CHIP_MAX_M` / `MAX_SIZE_M` 2000 -> 4000 (1024 px, 3.9 m per
pixel; the coarse-image cap still applies).
Bench (R3): pending. Decision: pending.

### E4 recall ceiling in the report ($0)

`recall_ceiling = shown / held_out` per row, macro in `run.json`, a column in W&B and `compare`. No agent change.
