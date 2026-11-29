# How well does assessor mode find changes?

**Status: PRELIMINARY (29 Nov 2026, 6:25 AM ET).** All numbers are from the DEV half, with labels that are not final.
The TEST half has not been used. It will be scored once, with the final labels.

## The evaluation set

- **Frame:** 4,000 parcels drawn at random from the 26,761 Barnstable parcels of at least 200 m2.
- **Labelled:** 700 of them (716 views): 400 at random, and 300 drawn from parcels where a first look, a MassGIS outline
  drawn from the 2025 photo, or the record's building year hinted at a change ([`eval/sample_enriched.py`](eval/sample_enriched.py)).
  Each parcel has a weight, so weighted numbers stand for the whole frame. Half is DEV, half is TEST, at random per stratum.
- **Labellers:** Claude Opus 5.5 and Claude Fable 5.2, working apart and without seeing any method's output
  ([`eval/LABELING.md`](eval/LABELING.md)). On the 402 random views they gave the same verdict for 80 % (kappa 0.55); 14
  views were "change" against "none". 168 single findings still need a third look.
- **Not done yet:** 234 of the 314 second labels of the enriched part, and the third looks. In the preliminary labels, a
  disputed finding in the random part counts as unsure. The enriched part uses the Opus labels alone.
- **No person has checked a label and nobody has been on site.** The labellers and the close-up checkers are Claude models,
  so they can share mistakes. All labels are from Barnstable: nothing is measured for the other 14 towns.

## Methods (DEV half, any change)

AP = average precision. All numbers are weighted. **The rows do not use exactly the same data:** the first two used 248
properties and the Opus labels alone, the methods of `ml/` used 292 views (unclear views left out), and the others used 351
properties. Compare them only roughly until the final run.

| Method | AP | Notes | Cost |
|---|---|---|---|
| One look at the whole property, Haiku 5.5 | 0.41-0.45 | four variants (photo size, effort) | $0.0004-0.0006 per view (batch) |
| One look, Sonnet 5.5, low effort | 0.53 | | $0.0057 per view (batch) |
| First look (5 runs together), then a Sonnet close-up check | 0.60 | pools 0.87, new buildings 0.98 (8 true) | $0.0061 per close-up (batch), plus the first looks |
| **First look, then a close-up check by Opus agents = the product** (release d) | **0.66** | buildings, pools and decks together: 0.74 | first look about $0.0005 per view; the checks ran on a Claude subscription, so no API price |
| MassGIS outlines drawn from the 2025 photo (M) | 0.25 | used as pointers for the close-up check | none |
| Classic change detection, shadows masked (A) | 0.35 | about half of each parcel is in shadow in one of the photos | CPU |
| Building segmentation, 2023 against 2025 (B) | 0.26 | new buildings 0.75 (8 views) | CPU |
| Pool detector (D) | 0.14 | fails on covered pools | CPU |
| One network that sees both photos (E) | 0.34 | pools 0.27 | CPU |
| M + A + B + E together | 0.47 | keeps 34 % of the changed views when 10 % of the views are kept | CPU, about 0.6 s per view |

Deep features (C) were only run on drawn views. Details, intervals, licences and timings are in [`ml/`](ml/README.md).

## The product, release `ma-20261129d` (DEV half, 351 properties)

Findings at 0.60 or more (shown as "likely"), counted per property, with 90 % bootstrap intervals:

| | True | Precision | Recall |
|---|---|---|---|
| **Any change** | 82 | **0.99** (0.95-1.00) | **0.46** (0.35-0.58) |
| Building, outbuilding, pool or deck | 49 | 0.98 (0.94-1.00) | 0.65 (0.51-0.81) |
| New building | 8 | 1.00 | 1.00 |
| Outbuilding | 19 | 0.94 (0.82-1.00) | 0.73 (0.56-0.88) |
| Pool | 12 | 1.00 | 0.70 (0.44-0.90) |
| Deck, porch or patio | 26 | 1.00 | 0.30 (0.10-0.52) |
| Addition | 11 | 1.00 | 0.26 (0.08-0.50) |
| Solar panels | 19 | 1.00 | 0.37 (0.20-0.72) |

- **It is rarely wrong, but it misses a lot,** above all decks, additions and solar panels. A "1.00" over a few properties
  means that no mistake was seen, not that there are none.
- **This is what the product does where the whole property had a first look.** Every labelled parcel had one. Two thirds
  of Barnstable and the other towns have not, so there the product misses far more.
- **"No visible change"** was right for 94 % of 198 DEV properties (weighted, 46 unclear ones left out), measured on release c. Where a
  first-look pointer at 50+ had no close-up check it was right for only 77 % (93 properties, release b, 19 unclear left
  out). Those properties are now "not checked".
- **Confidence** (cross-validated on 173 DEV close-ups, shown for groups with at least 7): said 0.02, was 0.01 (91);
  said 0.71, was 0.77 (7); said 0.94, was 0.94 (65).
- **Size** against the labelled outline (65 matched): median error 6 %, 86 % within 30 %. The labelled outlines are Claude's
  too. No size was measured on the ground. Outlines that run out of the close-up are "at least about".
- **Recall grew with the number of close-up checks.** Checking 536 weaker pointers (30-49: pools, additions, new
  buildings, docks) raised the recall from 0.40 to 0.46, and for pools from 0.52 to 0.70. This was tried once, on DEV.

## What fools the methods, and what helps

- **Shadows:** the sun stood on opposite sides in the two flights. An offset measured per property is fooled by this (46 % of
  100 m windows gave an impossible one). One smooth offset map from 400 m windows is used instead
  ([`shift_field.py`](shift_field.py)): the median offset is 0.19 m, and the windows agree with the map within 0.16 m (median).
- **Lean, blur, covers, trees:** the close-up check has to say what is at the spot in each year, and it has a reason for
  each of these. Of 4,596 pointers, 2,189 were confirmed, 1,195 were already there in 2023, 300 were lean or view angle, 266
  could be moved, 208 were hidden in 2023 and 158 were shadow. The rest had other reasons.

## Time and cost

- **Opening an address:** all photos and results are made in advance. On dev, a property took about 0.25 s and a photo
  0.4-0.6 s (a few requests from one laptop).
- **Photos for all 15 towns** (160,918 parcels, 163,622 views, 47 GB): 17 minutes on a 64-vCPU server, plus about 20 minutes to
  decode the MassGIS files.
- **First look:** about $0.0005 per view in batches, so about $14 for Barnstable and $82 for the Cape (calculated from 5,905
  views).
- **Close-up checks:** 4,596 so far, by agents on a Claude subscription, about 5-10 checks per minute per agent. There is no API
  price for this method. The nearest measured one is Sonnet at $0.0061 per close-up, which is less accurate. At one
  close-up per view (the sample's rate at pointers of 30+ is higher), that would be roughly $165 for Barnstable and $1,000
  for the Cape (rough, extrapolated).
- The Cape has never had a full run. Projections for it are calculated.

## Run it again

`eval/score.py` scores any method. `eval/merge.py` makes the final labels. `calibrate.py` and `eval/size_and_none.py` use DEV
only. `ml/run_eval.sh` scores the non-LLM methods and reports TEST once.
