# How well does assessor mode find changes?

**Status: final (29 Nov 2026).** The method, its thresholds and the calibration were set with the DEV half only, then
the TEST half was scored once. Nothing was changed after it. The numbers come from `eval/results/final_dev.json` and
`eval/results/final_test.json`.

## The evaluation set

- **Frame:** 4,000 parcels drawn at random from the 26,761 Barnstable parcels of at least 200 m2.
- **Labelled:** 700 of them (716 views): 400 at random, and 300 drawn from parcels where a first look, a MassGIS outline
  drawn from the 2025 photo, or the record's building year hinted at a change ([`eval/sample_enriched.py`](eval/sample_enriched.py)).
  Each parcel has a weight, so weighted numbers stand for the whole frame. Half is DEV, half is TEST, at random per stratum.
- **Labellers:** Claude Opus 5.5 and Claude Fable 5.2 labelled all 716 views, working apart and without seeing any method's
  output ([`eval/LABELING.md`](eval/LABELING.md)). They gave the same verdict for 76 % of the views (kappa 0.57; 80 %, kappa
  0.55 on the 402 random views). 228 single findings agreed and 484 were disputed. Eight Claude Opus agents took a third
  look at the disputed ones, without names or method output: 137 real, 135 not, 212 unsure. I checked 6 of them on
  the photos, on two random sheets, and agreed with all 6. Unsure findings count neither for nor against a method.
- **Files:** [`eval/labels/`](eval/labels/) (final labels, agreement and the 484 decisions). The labels have no owner data.
- **No person has checked a label and nobody has been on site.** The labellers and the close-up checkers are Claude models,
  so they can share mistakes. All labels are from Barnstable: nothing is measured for the other 14 towns.

## Methods, scored on the same properties with the same script

AP = average precision. Every number is per property and weighted to the Barnstable frame, with 90 % bootstrap
intervals. DEV has 351 properties, TEST 349. Properties whose only labels are unsure are left out of "any change". The
product uses its own threshold (0.60 = "likely"). Each other method uses the threshold with the best F1 on DEV.

**Any change**

| Method | AP, DEV | AP, TEST | Precision, TEST | Recall, TEST | Cost |
|---|---|---|---|---|---|
| **First look, then a close-up check by Opus agents = the product** (release f) | 0.71 | 0.61 (0.56-0.74) | **0.99** (0.97-1.00) | 0.48 (0.37-0.59) | first look about $0.0005 per view, checks on a Claude subscription (no API price) |
| One look at the whole property, Sonnet 5.5, low effort | 0.62 | **0.66** (0.58-0.76) | 0.49 | **0.71** | $0.0057 per view (batch) |
| M + A + B + E together (logistic model) | 0.44 | 0.61 (0.50-0.72) | 0.55 | 0.56 | CPU, about 0.6 s per view |
| First look, then a Sonnet close-up check | 0.58 | 0.60 (0.54-0.72) | 0.63 | **0.71** | $0.0061 per close-up (batch), plus the first looks |
| One look, Haiku 5.5 (three efforts, one earlier run) | 0.53-0.54 | 0.42-0.49 | 0.35-0.44 | 0.45-0.69 | $0.0004-0.0006 per view (batch) |
| One network that sees both photos (E) | 0.36 | 0.44 (0.32-0.57) | 0.40 | 0.41 | CPU |
| Classic change detection, shadows masked (A) | 0.37 | 0.34 (0.24-0.45) | 0.30 | 0.55 | CPU |
| Building segmentation, 2023 against 2025 (B) | 0.27 | 0.34 (0.25-0.46) | 0.22 | 0.56 | CPU |
| MassGIS outlines drawn from the 2025 photo (M) | 0.29 | 0.26 (0.22-0.36) | 0.35 | 0.18 | none |
| Pool detector (D) | 0.16 | 0.23 (0.16-0.35) | 0.40 | 0.08 | CPU |

**Buildings, pools and decks only, AP on TEST:** the product 0.58 (0.49-0.74), M + A + B + E 0.56, one look with Sonnet
0.54, Sonnet close-up 0.51, E 0.45, Haiku 0.37-0.42, B 0.34. On DEV: 0.74 for the product, 0.58 for one Sonnet look.

**By average precision there is no clear winner on TEST.** For any change, Sonnet's AP is the highest. The 90 % interval
of "product minus the other method" includes zero for one Sonnet look (-0.13 to 0.10), for the Sonnet close-up
(-0.06 to 0.12) and for M + A + B + E (-0.11 to 0.19). It is above zero for all the others (E's lower end is 0.04). For
buildings, pools and decks, the interval includes zero for the same three and for E.

**The product was chosen for its precision.** An assessor acts on single properties, so a wrong "likely" costs them a
visit. On DEV, I asked how many changes each method finds when its precision must be at least 95 %: **53 %
for the product, 9 % at most for every other method** (buildings, pools and decks: 68 %, against 27 % at most). The
cut-offs for this comparison were picked on the same DEV labels, so it is a little optimistic for every method. It was
added after the TEST run, uses DEV only and changed nothing. On TEST, at the fixed thresholds, "likely" was right 99 % of
the time. The others were right at most 63 % of the time, but two of them found 71 % of the changes against 48 %.

Deep features (C) were only run on drawn views. The non-LLM methods were also scored per view by their own script
(`ml/results/final/`, details in [`ml/`](ml/README.md)).

## The product, release `ma-20261129f`

Findings at 0.60 or more ("likely"), counted per property:

| | True, DEV / TEST | Precision, DEV | Precision, TEST | Recall, DEV | Recall, TEST |
|---|---|---|---|---|---|
| **Any change** | 95 / 88 | 1.00 | **0.99** (0.97-1.00) | 0.51 | **0.48** (0.37-0.59) |
| Building, outbuilding, pool or deck | 57 / 58 | 0.98 | 0.98 (0.95-1.00) | 0.66 | 0.49 (0.35-0.65) |
| New building | 8 / 5 | 1.00 | 1.00 | 1.00 | 1.00 |
| Addition | 12 / 11 | 1.00 | 0.89 (0.67-1.00) | 0.33 | 0.73 (0.50-0.92) |
| Outbuilding | 20 / 20 | 0.86 | 0.95 (0.83-1.00) | 0.53 | 0.38 (0.19-0.64) |
| Pool | 13 / 13 | 1.00 | 0.91 (0.75-1.00) | 0.72 | 0.54 (0.27-0.93) |
| Deck, porch or patio | 32 / 36 | 0.96 | 1.00 | 0.44 | 0.43 (0.28-0.62) |
| Solar panels | 20 / 14 | 1.00 | 1.00 | 0.39 | 0.31 (0.14-0.61) |
| Paving | 31 / 23 | 1.00 | 1.00 | 0.44 | 0.44 (0.26-0.70) |
| Demolition | 6 / 12 | 1.00 | 0.89 (0.67-1.00) | 0.33 | 0.67 (0.42-0.90) |

Docks, site work and "other" have 10 true properties on TEST together; they are in the JSON file.

- **It is rarely wrong, but it misses about half of the changes,** also where the whole property had a first look. Every
  labelled parcel had one. Two thirds of Barnstable and the other 14 towns had none, so it misses far more there.
- **With "possible" changes (0.20 or more):** TEST precision 0.92 (0.86-0.98), recall 0.50 (0.40-0.62). That adds only a
  little recall.
- **"No visible change"** was right for 0.90 (0.86-0.93) of the TEST properties (268 of them, 41 unclear left out, 23 wrong). On
  DEV it was 0.92 (0.88-0.95). **So about 1 in 10 of these properties does have a change that the labels show.** The app's
  confidence for it was set from DEV.
- **Confidence on TEST** (said, then was right; weighted): 0.43, 0.20 (7 findings); 0.79, 0.94 (22); 0.98, 0.98 (68). On
  TEST, "possible" findings said too much, but there are only 7. DEV shows the same (0.42, 0.21, 14 findings).
- **Size** against the labelled outline, TEST (87 matched): median error 10 %, 78 % within 30 %, and one in ten
  is off by 89 % or more. DEV: 9 %, 77 %. Every outline is Claude's, and no size was measured on the ground. Outlines that run out of
  the close-up are "at least about".
- **More close-up checks raised the recall on DEV.** The last round (p3, 1,602 pointers) raised it from 0.39 to 0.51
  for any change and the AP from 0.61 to 0.71. This was decided on DEV, before TEST.
- **A wide view of the numbers:** many kinds have only a few true properties. A "1.00" over a few properties means that no mistake was
  seen, not that there are none. Gaps between DEV and TEST, such as additions (0.33 and 0.73), show how unsure the
  per-kind numbers are.

### Limits of these numbers

- **AP breaks ties in file order.** The product gives a score of 0 to every property it does not flag, so its AP depends on that
  order. Its 90 % interval is not centred on it.
- The DEV half was used for the calibration and for choosing this product, so its numbers are optimistic. TEST was
  scored once by `eval/final_test.py` and once by `ml/run_eval.sh` (the non-LLM methods, per view). The production checks also ran on TEST parcels, as on all others, without their labels.
  The pictures I looked at to check outlines and rulings were not limited to DEV, so they may include TEST pictures. I
  changed nothing in the method because of them.
- The enriched parcels were drawn with the help of a Haiku first look, MassGIS outlines and the records. The weights correct
  for that, but a change that none of them hinted at comes only from the random part and from low-weight draws.
- E's networks learned from unlabelled pictures of both halves, also TEST, as "no change" (see [`ml/README.md`](ml/README.md)).
- The weights stand for the 4,000-parcel frame of Barnstable parcels of at least 200 m2.

## After the TEST run: more spot checks (release `ma-20261129g`)

The Anthropic API was at its usage limit, so two thirds of Barnstable had no first look. The model mix (M + A + B + E,
no API) now points at places there too ([`ml/batch.py`](ml/batch.py), [`fused_pointers.py`](fused_pointers.py)). The
same close-up check decides. **The scored method did not change:** the calibration is identical, and all 700 evaluated
properties are the same as in release f, so the TEST numbers above still hold for them. They say nothing about how
complete these spot checks are.

- **Pointers:** on the DEV half, 49 % of the model mix's candidates at 0.20 or more are real (308 per 1,000 views), and
  64 % at 0.30 or more (175 per 1,000 views). The fusion was fitted on DEV, with cross-fitting (no view is scored by a
  model that learned from its label).
- **Check on DEV:** 47 of those pointers (0.20 or more) were at places that nothing had checked yet. Agents checked them without seeing labels, and
  the release's calibration scored them. 13 scored as likely: 12 right, 0 wrong, 1 unclear. The one "possible" one was wrong.
  Of the 33 others, none was at a labelled change (5 unclear). This is a small test, Claude made both the labels and the
  checks, and these 47 checks are in no release.
- **In Barnstable:** 18,228 views in 27 minutes on 64 vCPU, 0 failures (about 5.9 CPU seconds per view, not the 0.56 s
  from the Mac that the old estimate used). 2,769 new pointers at 0.20 or more, all checked: 871 real, 779 of them "likely". The
  share of "likely" falls with the score: 48 % at 0.50 or more, 18 % at 0.20 to 0.25.
- **These properties are "spot checked".** The app says "Only likely spots were checked here, not the whole property". They
  never count as checked, and never get "No visible change".
- **This puts a trained model into the live pipeline** (it picks places to look, never the answer). Its networks started from ImageNet-trained
  weights. Legal should look at this before a paid launch ([`ml/README.md`](ml/README.md), Licences).

## What fools the methods, and what helps

- **Shadows:** the sun stood on opposite sides in the two flights. An offset measured per property is fooled by this (46 % of
  100 m windows gave an impossible one). One smooth offset map from 400 m windows is used instead
  ([`shift_field.py`](shift_field.py)): the median offset is 0.19 m, and the windows agree with the map within 0.16 m (median).
- **Lean, blur, covers, trees:** the close-up check has to say what is at the spot in each year, and it has a reason for
  each of these. Of 6,992 pointers, 2,676 were confirmed, 2,073 were already there in 2023, 548 were hidden in 2023,
  443 could be moved, 392 were lean or view angle and 291 were shadow. The rest had other reasons.

## Time and cost

- **Opening an address:** all photos and results are made in advance. On dev, a property took about 0.25 s and a photo
  0.4-0.6 s (a few requests from one laptop).
- **Photos for all 15 towns** (160,918 parcels, 163,622 views, 47 GB): 17 minutes on a 64-vCPU server, plus about 20 minutes to
  decode the MassGIS files.
- **First look:** about $0.0005 per view in batches, so about $14 for Barnstable and $82 for the Cape (calculated from 5,905
  views).
- **Close-up checks:** 6,992, by agents on a Claude subscription, about 5-10 checks per minute per agent. There is no API
  price for this method. The nearest measured one is Sonnet at $0.0061 per close-up, which is less accurate. At one
  close-up per view (the sample's rate at pointers of 30+ is higher), that would be roughly $165 for Barnstable and $1,000
  for the Cape (rough, extrapolated).
- The Cape has never had a full run. Projections for it are calculated.

## Run it again

`eval/score.py` scores any method, and `eval/final_test.py` does the one TEST run (`--rehearse` uses DEV). `eval/merge.py` makes the final labels. `calibrate.py` and `eval/size_and_none.py` use DEV
only. `ml/run_eval.sh` scores the non-LLM methods and reports TEST once.
