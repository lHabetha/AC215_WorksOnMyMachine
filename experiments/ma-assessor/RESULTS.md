# Assessor mode: address search evaluation

Release `dev-20261129` (built by `build_release.py` from `base/{parcels,records}.parquet`, no pipeline results), 29 Nov
2026, this Mac (Apple silicon), `eval_address.py`. 3,000 addresses per seed, 200 per town, each rewritten in up to
21 ways. A case is a hit if any parcel with the same `SITE_ADDR` in the same town is in the list.

Cases that more than 5 parcels share (same number and street in the town, mostly `0 MAIN ST`-style lots without a
number) are counted apart: no top-5 list can tell them apart.

| group | seed 1 (tuned on) top-1 / top-5 | seed 2 top-1 / top-5 |
|---|---|---|
| exact meaning (19 rewrites) | 97.3 % / **99.90 %** (32,595 cases, 31 missed) | 97.6 % / **99.95 %** (32,655, 16 missed) |
| one typo in the street name | 98.4 % / **99.86 %** (2,806, 4 missed) | 98.0 % / **99.68 %** (2,794, 9 missed) |
| typeahead (number + 3-8 letters) | 68.4 % / 90.6 % | 68.4 % / 90.9 % |
| shared by more than 5 parcels | 84.1 % / 89.7 % | 82.5 % / 90.8 % |

Latency of `ReleaseStore.suggest` (all ~40,000 queries of a seed, one thread): p50 0.7 ms, p90 4 ms, p99 9.5-11.5 ms,
max 28 ms (long Main Streets where the typed number does not exist: nearest numbers are looked up on many streets).

Seed 2 was not used to tune, with one exception: the last change (a typo in the words "Route" and "Rear") was made
after reading the typo misses of both seeds. Before it, seed 2 had 98.9 % top-5 on typos.

What is left (examples from `results/eval_address_seed*.txt`):
- Typeahead with no place: "9 pleasa" matches Pleasant St in four towns before Pleasant Park Ave in Hyannis. The
  list is right, the wanted one is just not in the first five.
- No suffix where the name is a common word: "42 East, Sandwich" (East Road), "17 4th, Wellfleet" (4th Avenue).
- Typos in short names or in type words: "55 aos rd" (Amos Rd; Moss Rd is as close), "65 captains wak" (Walk).
- Odd records: "9--11 BOARDWALK ROAD", "154-U-3&4 OLD WHARF ROAD DP" written as units.
